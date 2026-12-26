"""Гарантии контрактов ExtractFrames DTO: канонизация timestamps, границы и сериализация.

Хрупкая валидация на входе ломает создание job, fingerprint и идемпотентность повторного запроса.
"""

from uuid import uuid4

import pytest
from pydantic import ValidationError

from src.application.frame_extraction.dtos import ExtractFramesExecution, ExtractFramesSpec
from src.application.processing.fingerprints import build_fingerprint

pytestmark = pytest.mark.unit


def test_timestamps_canonicalize_to_sorted_unique_when_unsorted_or_duplicated() -> None:
    spec = ExtractFramesSpec(timestamps_ms=(2000, 0, 2000, 1000, 0))

    assert spec.timestamps_ms == (0, 1000, 2000)


@pytest.mark.parametrize(
    "timestamps_ms",
    [
        (),
        tuple(range(33)),
        (-1,),
    ],
)
def test_timestamps_are_rejected_when_empty_too_many_or_negative(timestamps_ms: tuple[int, ...]) -> None:
    with pytest.raises(ValidationError):
        ExtractFramesSpec(timestamps_ms=timestamps_ms)


@pytest.mark.parametrize("max_side", [255, 4097])
def test_max_side_is_rejected_when_out_of_range(max_side: int) -> None:
    with pytest.raises(ValidationError):
        ExtractFramesSpec(timestamps_ms=(0,), max_side=max_side)


def test_equivalent_timestamp_lists_dump_equal_json_and_fingerprints() -> None:
    left = ExtractFramesSpec(timestamps_ms=(2000, 0, 2000, 1000))
    right = ExtractFramesSpec(timestamps_ms=(0, 1000, 2000))
    asset_id = uuid4()

    left_json = left.model_dump(mode="json")
    right_json = right.model_dump(mode="json")
    left_fp = build_fingerprint(
        asset_id=asset_id,
        operation="frame_extraction",
        spec=left_json,
        schema_version=1,
        processor_version="1",
        result_version=1,
    )
    right_fp = build_fingerprint(
        asset_id=asset_id,
        operation="frame_extraction",
        spec=right_json,
        schema_version=1,
        processor_version="1",
        result_version=1,
    )

    assert left_json == right_json
    assert left_fp == right_fp


def test_execution_defaults_are_hold_last_jpeg_quality_90_and_444() -> None:
    execution = ExtractFramesExecution(extraction_version="1")

    assert execution.selection == "hold_last"
    assert execution.jpeg_quality == 90
    assert execution.jpeg_subsample == "444"
