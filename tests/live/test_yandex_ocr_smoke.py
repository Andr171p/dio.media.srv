"""Live smoke против реального Yandex OCR (платно). Только с MEDIA_LIVE=1."""

from __future__ import annotations

import os
from io import BytesIO

import pytest
from PIL import Image, ImageDraw, ImageFont

pytestmark = [pytest.mark.live_provider, pytest.mark.slow]


def _png(*, text: str = "DIOS ERR-10427", size=(420, 120), rotate: int = 0) -> tuple[bytes, int, int]:
    image = Image.new("RGB", size, (255, 255, 255))
    draw = ImageDraw.Draw(image)
    try:
        font = ImageFont.truetype("arial.ttf", 28)
    except OSError:
        font = ImageFont.load_default()
    draw.text((20, 40), text, fill=(0, 0, 0), font=font)
    if rotate:
        image = image.rotate(rotate, expand=True)
    buffer = BytesIO()
    image.save(buffer, format="PNG")
    return buffer.getvalue(), image.width, image.height


@pytest.mark.asyncio
async def test_yandex_ocr_live_smoke_reads_identifier() -> None:
    if os.getenv("MEDIA_LIVE") != "1":
        pytest.skip("Set MEDIA_LIVE=1 and real YANDEX_OCR_* to run")

    from tests.e2e.harness.env import apply_e2e_env

    apply_e2e_env(providers="live")
    if not os.getenv("YANDEX_OCR_API_KEY") or not os.getenv("YANDEX_OCR_FOLDER_ID"):
        pytest.skip("YANDEX_OCR_API_KEY and YANDEX_OCR_FOLDER_ID required")

    from src.application.images.dtos import PreparedImage
    from src.infra.providers.yandex_cloud.ocr.config import YandexOcrConfig
    from src.infra.providers.yandex_cloud.ocr.sync import YandexOcrRecognizer

    content, width, height = _png()
    image = PreparedImage(content=content, mime_type="image/png", width=width, height=height)
    recognizer = YandexOcrRecognizer(YandexOcrConfig())  # type: ignore[call-arg]

    response = await recognizer.recognize(image, model="page", languages=("en", "ru"))

    assert response.result is not None
    assert "ERR-10427" in response.result.text or "10427" in response.result.text
    assert response.usage is not None


@pytest.mark.asyncio
async def test_yandex_ocr_live_rotation_contract() -> None:
    """Физически повёрнутое изображение: либо корректный текст, либо явный ProviderError.

    Адаптер не должен молча возвращать пустой/ломаный результат при ANGLE_90.
    """

    if os.getenv("MEDIA_LIVE") != "1":
        pytest.skip("Set MEDIA_LIVE=1 and real YANDEX_OCR_* to run")

    from tests.e2e.harness.env import apply_e2e_env

    apply_e2e_env(providers="live")
    if not os.getenv("YANDEX_OCR_API_KEY") or not os.getenv("YANDEX_OCR_FOLDER_ID"):
        pytest.skip("YANDEX_OCR_API_KEY and YANDEX_OCR_FOLDER_ID required")

    from src.application.images.dtos import PreparedImage
    from src.application.inference.provider_errors import ProviderError
    from src.infra.providers.yandex_cloud.ocr.config import YandexOcrConfig
    from src.infra.providers.yandex_cloud.ocr.sync import YandexOcrRecognizer

    content, width, height = _png(text="ROTATE-CHECK-42", rotate=90)
    image = PreparedImage(content=content, mime_type="image/png", width=width, height=height)
    recognizer = YandexOcrRecognizer(YandexOcrConfig())  # type: ignore[call-arg]

    try:
        response = await recognizer.recognize(image, model="page", languages=("en", "ru"))
    except ProviderError as exc:
        assert exc.code in {"unsupported_coordinate_rotation", "image_dimensions_mismatch"} or exc.error_type
        return

    # Если провайдер вернул ANGLE_0 после нормализации — текст должен быть читаемым.
    assert "ROTATE" in response.result.text or "42" in response.result.text
