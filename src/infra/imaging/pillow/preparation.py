from typing import Final, cast

import asyncio
from collections.abc import Buffer
from concurrent.futures import Executor
from contextlib import ExitStack
from contextvars import copy_context
from io import BytesIO
from struct import error as StructError  # noqa: N812

from PIL import Image, ImageCms, ImageFile, ImageOps, UnidentifiedImageError

from src.application.imaging.dtos import PreparedImage
from src.application.imaging.exceptions import ImageTooLargeError, InvalidImageError, UnsupportedImageFormatError

from .config import PillowConfig

_SUPPORTED_FORMATS: Final[tuple[str, ...]] = ("JPEG", "PNG", "WEBP", "BMP", "TIFF")
_SUPPORTED_FORMAT_SET: Final[frozenset[str]] = frozenset(_SUPPORTED_FORMATS)


class _LimitedBuffer(BytesIO):
    def __init__(self, limit: int) -> None:
        super().__init__()
        self._limit = limit

    def write(self, buffer: Buffer, /) -> int:
        size = memoryview(buffer).nbytes

        if self.tell() + size > self._limit:
            raise ImageTooLargeError(f"Encoded image exceeds {self._limit} bytes")

        return super().write(buffer)


def _validate_input(
    content: bytes,
    config: PillowConfig,
) -> None:
    if not content:
        raise InvalidImageError("Image content is empty")

    if len(content) > config.max_input_bytes:
        raise ImageTooLargeError(f"Image size exceeds {config.max_input_bytes} bytes")


def _validate_dimensions(image: Image.Image, config: PillowConfig) -> None:
    width, height = image.size

    if width <= 0 or height <= 0:
        raise InvalidImageError("Image has invalid dimensions")

    if width > config.max_width:
        raise ImageTooLargeError(f"Image width exceeds {config.max_width} pixels")

    if height > config.max_height:
        raise ImageTooLargeError(f"Image height exceeds {config.max_height} pixels")

    if width * height > config.max_pixels:
        raise ImageTooLargeError(f"Image exceeds {config.max_pixels} pixels")


def _validate_frame_count(image: Image.Image) -> None:
    if image.format == "TIFF":
        # Для TIFF не обходим всю цепочку страниц.
        # Достаточно проверить наличие второй страницы.
        try:
            image.seek(1)
        except EOFError:
            image.seek(0)
            return

        raise UnsupportedImageFormatError("Multi-page images are not supported")

    if getattr(image, "n_frames", 1) != 1:
        raise UnsupportedImageFormatError("Multi-frame images are not supported")


def _decode_image(content: bytes, config: PillowConfig) -> Image.Image:
    """Безопасное декодирование, выполняет:

    - ограничение набора декодеров, которое Pillow будет использовать;
    - проверяет размеры до полноценной загрузки пикселей, за счёт Pillow lazy loading;
    - повторную проверку размеров после EXIF transpose.
    """

    try:
        with BytesIO(content) as stream, Image.open(stream, formats=_SUPPORTED_FORMATS) as source:
            if source.format not in _SUPPORTED_FORMAT_SET:
                raise UnsupportedImageFormatError("Unsupported image format")

            _validate_dimensions(source, config)
            _validate_frame_count(source)

            source.load()

            ImageOps.exif_transpose(source, in_place=True)

            _validate_dimensions(source, config)

            return _normalize_color(source, config)

    except (Image.DecompressionBombError, Image.DecompressionBombWarning) as exc:
        raise ImageTooLargeError("Image exceeds safe decoding limits") from exc

    except UnidentifiedImageError as exc:
        raise InvalidImageError("Unrecognized or unsupported image format") from exc

    except (OSError, SyntaxError, ValueError, EOFError, OverflowError, StructError) as exc:
        raise InvalidImageError("Failed to decode image") from exc


def _normalize_color(image: Image.Image, config: PillowConfig) -> Image.Image:
    has_alpha = "A" in image.getbands() or "transparency" in image.info
    icc_profile = image.info.get("icc_profile")

    with ExitStack() as stack:
        if image.mode in {"I;16", "I;16L", "I;16B", "I;16N"}:
            if has_alpha:
                raise UnsupportedImageFormatError("16-bit transparency is not supported")

            # Приводим 16-битный grayscale к 8-битному, сохраняя весь диапазон яркости.
            integer = stack.enter_context(image.convert("I"))

            scaled = stack.enter_context(integer.point(lambda value: value * (255 / 65535)))

            color = stack.enter_context(scaled.convert("L"))

        elif image.mode in {"1", "L", "LA"}:
            color = stack.enter_context(image.convert("L"))

        elif image.mode in {"RGB", "CMYK"}:
            color = image

        elif image.mode in {"RGBA", "P", "PA", "YCbCr"}:
            if has_alpha:
                rgba = stack.enter_context(image.convert("RGBA"))

                color = stack.enter_context(rgba.convert("RGB"))
            else:
                color = stack.enter_context(image.convert("RGB"))

        else:
            raise UnsupportedImageFormatError(f"Unsupported image mode: {image.mode}")

        rgb = _convert_to_srgb(color, icc_profile, config)

        if not has_alpha:
            return rgb

        with (
            rgb,
            image.convert("RGBA") as rgba,
            rgba.getchannel("A") as alpha,
            Image.new("RGB", image.size, config.background_color) as background,
        ):
            return Image.composite(
                rgb,
                background,
                alpha,
            )


def _convert_to_srgb(image: Image.Image, icc_profile: bytes | None, config: PillowConfig) -> Image.Image:
    if icc_profile is None:
        return image.convert("RGB")

    if not isinstance(icc_profile, bytes) or not icc_profile:
        raise InvalidImageError("Invalid ICC color profile")

    if len(icc_profile) > config.max_icc_profile_bytes:
        raise ImageTooLargeError("ICC color profile exceeds size limit")

    try:
        with BytesIO(icc_profile) as source_profile:
            converted = ImageCms.profileToProfile(
                image,
                source_profile,
                ImageCms.createProfile("sRGB"),
                outputMode="RGB",
            )
            # Pillow only returns None for in-place conversions.
            return cast(Image.Image, converted)

    except ImageCms.PyCMSError as exc:
        raise InvalidImageError("Failed to convert image color profile") from exc


def _encode_png(image: Image.Image, config: PillowConfig) -> bytes:
    image.info.clear()

    with _LimitedBuffer(config.max_output_bytes) as buffer:
        image.save(
            buffer,
            format="PNG",
            compress_level=config.png_compress_level,
            optimize=False,
            icc_profile=None,
            exif=b"",
        )

        return buffer.getvalue()


class PillowImagePreparer:
    def __init__(self, config: PillowConfig, *, executor: Executor | None = None) -> None:
        if ImageFile.LOAD_TRUNCATED_IMAGES:
            raise RuntimeError("Truncated image loading must be disabled")

        self._config = config
        self._executor = executor

        self._slots = asyncio.BoundedSemaphore(config.max_concurrent_preparations)

    async def prepare(self, content: bytes, /) -> PreparedImage:
        _validate_input(content, self._config)

        await self._slots.acquire()

        try:
            loop = asyncio.get_running_loop()
            context = copy_context()

            future = loop.run_in_executor(self._executor, context.run, self._prepare_sync, content)
        except BaseException:
            self._slots.release()
            raise

        future.add_done_callback(self._on_preparation_done)

        return await asyncio.shield(future)

    def _on_preparation_done(self, future: asyncio.Future[PreparedImage]) -> None:
        self._slots.release()

        if not future.cancelled():
            future.exception()

    def _prepare_sync(self, content: bytes) -> PreparedImage:
        with _decode_image(content, self._config) as image:
            encoded = _encode_png(image, self._config)

            return PreparedImage(content=encoded, mime_type="image/png", width=image.width, height=image.height)
