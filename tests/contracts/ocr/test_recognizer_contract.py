"""Контракт ``OcrRecognizer``: корректный InferenceResponse и явные ошибки.

Любая реализация должна соблюдать этот контракт — иначе ломаются recovery и публикация.
"""

from __future__ import annotations

import pytest

from src.application.imaging.dtos import PreparedImage
from src.application.inference import InferenceResponse
from src.application.inference.provider_errors import ProviderError, ProviderErrorType
from src.application.ocr.dtos import OcrLine, OcrResult, Point
from src.application.ocr.exceptions import UnsupportedOcrConfigurationError
from tests.support.fakes.recognizers import FakeOcrRecognizer


@pytest.mark.unit
@pytest.mark.asyncio
async def test_recognizer_returns_inference_response(prepared_image: PreparedImage, success_recognizer) -> None:
    response = await success_recognizer.recognize(prepared_image, model="m1", languages=("en", "ru"))

    assert isinstance(response, InferenceResponse)
    assert isinstance(response.result, OcrResult)
    assert response.result.text == "contract-ok"
    assert response.usage is not None


@pytest.mark.unit
@pytest.mark.asyncio
async def test_recognizer_accepts_empty_text_without_hiding_errors(
    prepared_image: PreparedImage,
    empty_text_recognizer,
) -> None:
    response = await empty_text_recognizer.recognize(prepared_image, model="m1", languages=("en",))

    assert response.result.text == ""
    assert response.result.lines == ()


@pytest.mark.unit
@pytest.mark.asyncio
async def test_recognizer_reports_normalized_coordinates(prepared_image: PreparedImage) -> None:
    recognizer = FakeOcrRecognizer(
        result=OcrResult(
            text="x",
            width=100,
            height=50,
            lines=(
                OcrLine(
                    text="x",
                    polygon=(Point(x=0.0, y=0.0), Point(x=1.0, y=0.0), Point(x=1.0, y=1.0)),
                ),
            ),
        )
    )

    response = await recognizer.recognize(prepared_image, model="m1", languages=("en",))

    for point in response.result.lines[0].polygon:
        assert 0.0 <= point.x <= 1.0
        assert 0.0 <= point.y <= 1.0


@pytest.mark.unit
@pytest.mark.asyncio
async def test_recognizer_does_not_mask_provider_error_as_empty_result(prepared_image: PreparedImage) -> None:
    recognizer = FakeOcrRecognizer(
        error=ProviderError("test", ProviderErrorType.UNKNOWN, code="boom"),
    )

    with pytest.raises(ProviderError):
        await recognizer.recognize(prepared_image, model="m1", languages=("en",))


@pytest.mark.unit
def test_recognizer_rejects_unsupported_model_explicitly(prepared_image: PreparedImage) -> None:
    recognizer = FakeOcrRecognizer(validation_error=UnsupportedOcrConfigurationError("bad model"))

    with pytest.raises(UnsupportedOcrConfigurationError):
        recognizer.validate(prepared_image, model="unknown", languages=("en",))
