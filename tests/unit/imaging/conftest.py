"""Общие фикстуры для тестов image preparation (без OCR)."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from io import BytesIO

import pytest
from PIL import Image, ImageDraw

from src.infra.images.preparation.pillow import PillowConfig, PillowImagePreparer


@pytest.fixture
def pillow_config() -> PillowConfig:
    return PillowConfig(
        max_input_bytes=5 * 1024 * 1024,
        max_output_bytes=10 * 1024 * 1024,
        max_pixels=4_000_000,
        max_width=2000,
        max_height=2000,
        max_concurrent_preparations=2,
    )


@pytest.fixture
def preparer(pillow_config: PillowConfig):
    """Pillow — стабильный backend для unit CI без системного libvips."""

    executor = ThreadPoolExecutor(max_workers=2, thread_name_prefix="test-imaging")
    try:
        yield PillowImagePreparer(pillow_config, executor=executor)
    finally:
        executor.shutdown(wait=True, cancel_futures=True)


def encode_image(
    *,
    size: tuple[int, int] = (64, 48),
    mode: str = "RGB",
    fmt: str = "PNG",
    color=(200, 100, 50),
    **save_kwargs,
) -> bytes:
    image = Image.new(mode, size, color if mode != "L" else 128)
    draw = ImageDraw.Draw(image)
    draw.rectangle((8, 8, size[0] - 8, size[1] - 8), outline=0 if mode == "L" else (0, 0, 0))
    buffer = BytesIO()
    image.save(buffer, format=fmt, **save_kwargs)
    return buffer.getvalue()
