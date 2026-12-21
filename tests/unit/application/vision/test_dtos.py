"""Vision results enforce the consumer-facing schema and preserve capabilities evidence."""

import pytest
from pydantic import ValidationError

from src.application.vision.dtos import VisionResult
from src.application.vision.types import ImageKind

pytestmark = pytest.mark.unit


def test_vision_result_round_trip_preserves_unicode() -> None:
    result = VisionResult(
        kind=ImageKind.SCREENSHOT,
        description='Окно «Склад» 🧾\nQuery: "A & B"',
        observations=("Поле «Товар» заполнено.",),
        limitations=("Значение поля «Цена» не читается.",),
    )

    assert VisionResult.model_validate_json(result.model_dump_json()) == result


def test_vision_result_accepts_empty_fact_and_limitation_lists() -> None:
    result = VisionResult.model_validate(
        {
            "kind": "other",
            "description": "Однотонный фон.",
            "observations": [],
            "limitations": [],
        }
    )

    assert result.observations == result.limitations == ()


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("kind", "unknown"),
        ("description", " \n"),
        ("description", "a" * 8001),
        ("observations", ["a" * 1501]),
        ("observations", ["fact"] * 25),
        ("limitations", ["a" * 1001]),
        ("limitations", ["detail"] * 9),
        ("action", "unsupported"),
    ],
    ids=["kind", "blank", "long-description", "long-fact", "many-facts", "long-limit", "many-limits", "extra"],
)
def test_vision_result_rejects_fields_outside_public_contract(field: str, value: object) -> None:
    payload = {"kind": "screenshot", "description": "Окно", "observations": [], "limitations": [], field: value}

    with pytest.raises(ValidationError) as error:
        VisionResult.model_validate(payload)

    assert error.value.errors()[0]["loc"][0] == field
