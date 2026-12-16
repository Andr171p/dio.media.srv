from typing import Final

import asyncio
from concurrent.futures import Executor
from contextvars import copy_context

import pyvips

from src.application.imaging.dtos import PreparedImage
from src.application.imaging.exceptions import ImageTooLargeError, InvalidImageError, UnsupportedImageFormatError

from .config import PyVipsConfig

_SUPPORTED_LOADERS: Final[frozenset[str]] = frozenset(
    {
        "jpegload_buffer",
        "pngload_buffer",
        "webpload_buffer",
        "bmpload_buffer",
        "tiffload_buffer",
    }
)

_SINGLE_PAGE_COUNT: Final[int] = 1
_RGB_BANDS_COUNT: Final[int] = 3
_FIRST_BAND_INDEX: Final[int] = 0

_UCHAR_MAX: Final[float] = 255.0
_USHORT_MAX: Final[float] = 65535.0
_UINT_MAX: Final[float] = float(0xFFFFFFFF)

_UNSIGNED_MAX_BY_FORMAT: Final[dict[str, float]] = {
    "ushort": _USHORT_MAX,
    "uint": _UINT_MAX,
}
_UNSIGNED_INTEGER_FORMATS: Final[frozenset[str]] = frozenset(_UNSIGNED_MAX_BY_FORMAT)
_SIGNED_INTEGER_FORMATS: Final[frozenset[str]] = frozenset({"short", "int"})
_INTEGER_FORMATS: Final[frozenset[str]] = _UNSIGNED_INTEGER_FORMATS | _SIGNED_INTEGER_FORMATS

_TARGET_COLORSPACE: Final[str] = "srgb"
_TARGET_PIXEL_FORMAT: Final[str] = "uchar"
_OUTPUT_MIME_TYPE: Final = "image/png"
_OUTPUT_FORMAT: Final[str] = "PNG"


def _configure_vips_cache(config: PyVipsConfig) -> None:
    pyvips.cache_set_max(config.cache_max_operations)
    pyvips.cache_set_max_mem(config.cache_max_memory_bytes)
    pyvips.cache_set_max_files(config.cache_max_files)


def _validate_input(content: bytes, config: PyVipsConfig) -> None:
    if not content:
        raise InvalidImageError("Image content is empty")

    if len(content) > config.max_input_bytes:
        raise ImageTooLargeError(f"Image size exceeds {config.max_input_bytes} bytes")


def _validate_dimensions(width: int, height: int, config: PyVipsConfig) -> None:
    if width <= 0 or height <= 0:
        raise InvalidImageError("Image has invalid dimensions")

    if width > config.max_width:
        raise ImageTooLargeError(f"Image width exceeds {config.max_width} pixels")

    if height > config.max_height:
        raise ImageTooLargeError(f"Image height exceeds {config.max_height} pixels")

    if width * height > config.max_pixels:
        raise ImageTooLargeError(f"Image exceeds {config.max_pixels} pixels")


def _validate_single_page(image: pyvips.Image) -> None:
    if image.get_typeof("n-pages") != 0 and image.get("n-pages") != _SINGLE_PAGE_COUNT:
        raise UnsupportedImageFormatError("Multi-page images are not supported")


def _validate_icc_profile(image: pyvips.Image, config: PyVipsConfig) -> None:
    if image.get_typeof("icc-profile-data") == 0:
        return

    profile = image.get("icc-profile-data")
    if not isinstance(profile, (bytes, bytearray, memoryview)) or len(profile) == 0:
        raise InvalidImageError("Invalid ICC color profile")

    if len(profile) > config.max_icc_profile_bytes:
        raise ImageTooLargeError("ICC color profile exceeds size limit")


def _scale_to_uchar(image: pyvips.Image) -> pyvips.Image:
    if image.format not in _INTEGER_FORMATS:
        return image

    if image.hasalpha():
        raise UnsupportedImageFormatError("16-bit transparency is not supported")

    max_val = _UNSIGNED_MAX_BY_FORMAT.get(image.format)
    if max_val is not None:
        return (image * (_UCHAR_MAX / max_val)).cast(_TARGET_PIXEL_FORMAT)

    return image.cast(_TARGET_PIXEL_FORMAT)


def _normalize_channels(image: pyvips.Image, config: PyVipsConfig) -> pyvips.Image:
    current = _scale_to_uchar(image)

    if current.get_typeof("icc-profile-data") != 0:
        current = current.icc_transform(_TARGET_COLORSPACE)

    if current.hasalpha():
        current = current.flatten(background=list(config.background_color))

    if current.bands > _RGB_BANDS_COUNT:
        current = current.extract_band(_FIRST_BAND_INDEX, n=_RGB_BANDS_COUNT)

    if current.interpretation != _TARGET_COLORSPACE or current.bands != _RGB_BANDS_COUNT:
        current = current.colourspace(_TARGET_COLORSPACE)

    return current.cast(_TARGET_PIXEL_FORMAT)


def _normalize_image(image: pyvips.Image, config: PyVipsConfig) -> pyvips.Image:
    _validate_single_page(image)
    _validate_dimensions(image.width, image.height, config)
    _validate_icc_profile(image, config)

    rotated = image.autorot()
    _validate_dimensions(rotated.width, rotated.height, config)

    return _normalize_channels(rotated, config)


def _strip_metadata(image: pyvips.Image) -> pyvips.Image:
    """Убирает ICC/EXIF и прочий sidecar, чтобы PNG был нейтральным для OCR."""
    cleaned = image.copy()
    for field in ("icc-profile-data", "exif-data", "xmp-data", "iptc-data"):
        if cleaned.get_typeof(field) != 0:
            cleaned.remove(field)
    return cleaned


def _encode_png(image: pyvips.Image, config: PyVipsConfig) -> bytes:
    cleaned = _strip_metadata(image)
    encoded: bytes = cleaned.pngsave_buffer(compression=config.png_compress_level, interlace=False)

    if len(encoded) > config.max_output_bytes:
        raise ImageTooLargeError(f"Encoded image exceeds {config.max_output_bytes} bytes")

    return encoded


class PyVipsImagePreparer:
    def __init__(self, config: PyVipsConfig, *, executor: Executor | None = None) -> None:
        self._config = config
        self._executor = executor
        self._slots = asyncio.BoundedSemaphore(config.max_concurrent_preparations)
        _configure_vips_cache(config)

    async def prepare(self, content: bytes, /, *, max_side: int | None = None) -> PreparedImage:
        _validate_input(content, self._config)

        if max_side is not None and max_side < 1:
            raise ValueError("Maximum image side must be positive")

        await self._slots.acquire()

        try:
            loop = asyncio.get_running_loop()
            context = copy_context()

            future = loop.run_in_executor(self._executor, context.run, self._prepare_sync, content, max_side)
        except BaseException:
            self._slots.release()
            raise

        future.add_done_callback(self._on_preparation_done)

        return await asyncio.shield(future)

    def _on_preparation_done(self, future: asyncio.Future[PreparedImage]) -> None:
        self._slots.release()

        if not future.cancelled():
            future.exception()

    def _prepare_sync(self, content: bytes, max_side: int | None) -> PreparedImage:
        try:
            image = pyvips.Image.new_from_buffer(content, "", access="sequential")
        except pyvips.Error as exc:
            raise InvalidImageError("Failed to decode image") from exc

        loader = image.get("vips-loader") if image.get_typeof("vips-loader") != 0 else ""
        if loader not in _SUPPORTED_LOADERS:
            raise UnsupportedImageFormatError("Unsupported image format")

        try:
            prepared = _normalize_image(image, self._config)
            longest_side = max(prepared.width, prepared.height)
            if max_side is not None and longest_side > max_side:
                prepared = prepared.resize(max_side / longest_side)

            encoded = _encode_png(prepared, self._config)
        except pyvips.Error as exc:
            raise InvalidImageError("Failed to process image") from exc

        return PreparedImage(content=encoded, mime_type=_OUTPUT_MIME_TYPE, width=prepared.width, height=prepared.height)
