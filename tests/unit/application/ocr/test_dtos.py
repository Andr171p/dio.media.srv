"""Гарантии контрактов OCR DTO: нормализация, границы и сериализация.

Хрупкая валидация на входе ломает создание job и публикацию результата.
"""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from src.application.inference import ModelRef
from src.application.ocr.dtos import OcrExecution, OcrLine, OcrResult, OcrSpec, Point
from src.application.ocr.types import OcrMode


@pytest.mark.unit
def test_ocr_spec_defaults_mode_and_languages() -> None:
    spec = OcrSpec()

    assert spec.mode is OcrMode.FAST
    assert spec.languages == ("en", "ru")


@pytest.mark.unit
def test_ocr_spec_normalizes_and_deduplicates_languages() -> None:
    spec = OcrSpec(languages=("RU", "en", "ru", " En "))

    assert spec.languages == ("en", "ru")


@pytest.mark.unit
@pytest.mark.parametrize("code", ["r", "engl", "EN-US", "12", ""])
def test_ocr_spec_rejects_invalid_language_codes(code: str) -> None:
    with pytest.raises(ValidationError):
        OcrSpec(languages=(code,))


@pytest.mark.unit
def test_ocr_execution_requires_model_ref() -> None:
    execution = OcrExecution(model=ModelRef(provider="test", id="model-a"))

    assert execution.model.provider == "test"
    assert execution.model.id == "model-a"

    with pytest.raises(ValidationError):
        OcrExecution.model_validate({"model": {"provider": "", "id": "x"}})


@pytest.mark.unit
@pytest.mark.parametrize("coord", [-0.1, 1.1])
def test_normalized_coordinates_must_stay_in_unit_interval(coord: float) -> None:
    with pytest.raises(ValidationError):
        Point(x=coord, y=0.5)


@pytest.mark.unit
def test_empty_ocr_result_is_valid() -> None:
    result = OcrResult(text="", width=100, height=50, lines=())

    assert result.text == ""
    assert result.lines == ()


@pytest.mark.unit
def test_ocr_result_json_round_trip() -> None:
    result = OcrResult(
        text="hello",
        width=10,
        height=20,
        lines=(
            OcrLine(
                text="hello",
                polygon=(Point(x=0.0, y=0.0), Point(x=1.0, y=0.0), Point(x=1.0, y=1.0)),
                confidence=0.9,
            ),
        ),
    )

    restored = OcrResult.model_validate_json(result.model_dump_json())

    assert restored == result
