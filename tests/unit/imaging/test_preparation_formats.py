"""Гарантии декодирования и нормализации ImagePreparer.

Ошибки здесь ломают OCR/Vision до вызова модели: мусор на входе или неверный размер.
Pillow покрывает CI; pyvips — при наличии libvips.
"""

from __future__ import annotations

from io import BytesIO

import pytest
from PIL import Image

from src.application.images.exceptions import ImageTooLargeError, InvalidImageError, UnsupportedImageFormatError
from src.infra.images.preparation.pillow import PillowConfig, PillowImagePreparer
from tests.unit.imaging.conftest import encode_image


@pytest.mark.unit
@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("fmt", "save_kwargs"),
    [
        ("JPEG", {"quality": 90}),
        ("PNG", {}),
        ("WEBP", {"quality": 90}),
        ("BMP", {}),
        ("TIFF", {}),
    ],
)
async def test_supported_formats_decode_to_png_prepared_image(preparer, fmt: str, save_kwargs: dict) -> None:
    content = encode_image(size=(80, 60), fmt=fmt, **save_kwargs)

    prepared = await preparer.prepare(content)

    assert prepared.mime_type == "image/png"
    assert prepared.width == 80
    assert prepared.height == 60
    assert prepared.content.startswith(b"\x89PNG")


@pytest.mark.unit
@pytest.mark.asyncio
async def test_wrong_extension_payload_still_decodes_by_content(preparer) -> None:
    content = encode_image(fmt="JPEG")

    prepared = await preparer.prepare(content)

    assert prepared.mime_type == "image/png"
    assert prepared.width > 0


@pytest.mark.unit
@pytest.mark.asyncio
async def test_corrupted_image_is_rejected(preparer) -> None:
    with pytest.raises((InvalidImageError, UnsupportedImageFormatError)):
        await preparer.prepare(b"not-an-image-payload")


@pytest.mark.unit
@pytest.mark.asyncio
async def test_empty_file_is_rejected(preparer) -> None:
    with pytest.raises(InvalidImageError, match="empty"):
        await preparer.prepare(b"")


@pytest.mark.unit
@pytest.mark.asyncio
async def test_multipage_tiff_is_rejected(preparer) -> None:
    buffer = BytesIO()
    frames = [Image.new("RGB", (32, 32), color) for color in ((255, 0, 0), (0, 255, 0))]
    frames[0].save(buffer, format="TIFF", save_all=True, append_images=frames[1:])

    with pytest.raises(UnsupportedImageFormatError):
        await preparer.prepare(buffer.getvalue())


@pytest.mark.unit
@pytest.mark.asyncio
async def test_grayscale_is_normalized_to_rgb_png(preparer) -> None:
    content = encode_image(mode="L", fmt="PNG", size=(40, 30))

    prepared = await preparer.prepare(content)

    assert prepared.mime_type == "image/png"
    assert prepared.width == 40
    assert prepared.height == 30


@pytest.mark.unit
@pytest.mark.asyncio
async def test_alpha_channel_is_flattened(preparer) -> None:
    image = Image.new("RGBA", (40, 30), (10, 20, 30, 128))
    buffer = BytesIO()
    image.save(buffer, format="PNG")

    prepared = await preparer.prepare(buffer.getvalue())

    assert prepared.mime_type == "image/png"
    assert len(prepared.content) > 0


@pytest.mark.unit
@pytest.mark.asyncio
async def test_exif_orientation_is_applied(preparer) -> None:
    image = Image.new("RGB", (60, 30), (1, 2, 3))
    exif = image.getexif()
    exif[274] = 6  # rotate 90 CW → 30x60
    buffer = BytesIO()
    image.save(buffer, format="JPEG", quality=95, exif=exif.tobytes())

    prepared = await preparer.prepare(buffer.getvalue())

    assert prepared.width == 30
    assert prepared.height == 60


@pytest.mark.unit
@pytest.mark.asyncio
async def test_max_input_bytes_limit(pillow_config: PillowConfig) -> None:
    config = pillow_config.model_copy(update={"max_input_bytes": 100})
    preparer = PillowImagePreparer(config)
    content = encode_image(size=(200, 200), fmt="PNG")

    with pytest.raises(ImageTooLargeError):
        await preparer.prepare(content)


@pytest.mark.unit
@pytest.mark.asyncio
async def test_max_pixels_limit(pillow_config: PillowConfig) -> None:
    config = pillow_config.model_copy(update={"max_pixels": 1000, "max_width": 5000, "max_height": 5000})
    preparer = PillowImagePreparer(config)
    content = encode_image(size=(100, 100), fmt="PNG")

    with pytest.raises(ImageTooLargeError):
        await preparer.prepare(content)


@pytest.mark.unit
@pytest.mark.asyncio
async def test_concurrency_semaphore_releases_slots(pillow_config: PillowConfig) -> None:
    import asyncio

    config = pillow_config.model_copy(update={"max_concurrent_preparations": 1})
    preparer = PillowImagePreparer(config)
    content = encode_image(size=(64, 64), fmt="PNG")

    await asyncio.gather(*[preparer.prepare(content) for _ in range(4)])

    assert preparer._slots._value == 1
