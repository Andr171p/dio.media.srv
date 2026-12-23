"""Per-call Vision resizing preserves geometry and isolates concurrent OCR preparation."""

import asyncio
from concurrent.futures import ThreadPoolExecutor
from io import BytesIO

import pytest
from PIL import Image

from src.application.images.exceptions import ImageTooLargeError
from tests.support.vision import build_vision_png

pytestmark = pytest.mark.unit


@pytest.fixture
def vips() -> None:
    try:
        import pyvips
    except (ImportError, OSError):
        pytest.skip("Optional native libvips is unavailable")


async def test_concurrent_resize_does_not_change_other_requests(vips: None) -> None:
    from src.infra.images.preparation.vips import PyVipsConfig, PyVipsImagePreparer

    image = build_vision_png(1600, 800)
    small = build_vision_png()
    with ThreadPoolExecutor(max_workers=4) as executor:
        preparer = PyVipsImagePreparer(PyVipsConfig(max_concurrent_preparations=4), executor=executor)

        fast, accurate, ocr, unchanged = await asyncio.gather(
            preparer.prepare(image, max_side=640),
            preparer.prepare(image, max_side=1280),
            preparer.prepare(image),
            preparer.prepare(small, max_side=640),
        )

    for prepared, expected in zip(
        (fast, accurate, ocr, unchanged),
        ((640, 320), (1280, 640), (1600, 800), (96, 64)),
        strict=True,
    ):
        with Image.open(BytesIO(prepared.content)) as decoded:
            assert decoded.size == (prepared.width, prepared.height) == expected


async def test_resizing_still_enforces_encoded_output_size_limit(vips: None) -> None:
    from src.infra.images.preparation.vips import PyVipsConfig, PyVipsImagePreparer

    preparer = PyVipsImagePreparer(PyVipsConfig(max_output_bytes=64))

    with pytest.raises(ImageTooLargeError):
        await preparer.prepare(build_vision_png(1600, 800), max_side=640)
