"""Guarantees transcript JSON compatibility after speaker_overlaps was added.

Historical checkpoints without speaker_overlaps must still load, new
payloads must round-trip, and ChunkSpeakerOverlap must reject negative
timings. A failure here means S3 recovery cannot read old objects or
merged speaker statistics become silently untrustworthy.
"""

from __future__ import annotations

import json
from uuid import uuid4

import pytest
from pydantic import ValidationError

from src.application.transcription.dtos import (
    ChunkSpeakerOverlap,
    StoredRecognitionResponse,
    Transcript,
    TranscriptSegment,
)

CALL_ID = uuid4()
JOB_ID = uuid4()
SOURCE_KEY = "processing/job/chunk-0.wav"

_NUMERIC_OVERLAP_FIELDS = (
    "left_chunk_index",
    "right_chunk_index",
    "zone_start_ms",
    "zone_end_ms",
    "overlap_ms",
    "left_zone_ms",
    "right_zone_ms",
    "matched_words",
)


def _legacy_transcript_payload() -> dict[str, object]:
    return {
        "language": "ru",
        "duration_ms": 1000,
        "segments": [
            {
                "id": "1",
                "speaker": None,
                "text": "привет",
                "started_ms": 0,
                "ended_ms": 500,
            }
        ],
    }


def _speaker_overlap() -> ChunkSpeakerOverlap:
    return ChunkSpeakerOverlap(
        left_chunk_index=0,
        right_chunk_index=1,
        zone_start_ms=290_000,
        zone_end_ms=310_000,
        left_speaker="0:A",
        right_speaker="1:B",
        overlap_ms=1200,
        left_zone_ms=4000,
        right_zone_ms=3800,
        matched_words=6,
    )


def _valid_overlap_payload() -> dict[str, object]:
    return {
        "left_chunk_index": 0,
        "right_chunk_index": 1,
        "zone_start_ms": 1000,
        "zone_end_ms": 3000,
        "left_speaker": "0:A",
        "right_speaker": "1:B",
        "overlap_ms": 400,
        "left_zone_ms": 1500,
        "right_zone_ms": 1400,
        "matched_words": 2,
    }


@pytest.mark.unit
def test_legacy_transcript_validates_when_speaker_overlaps_are_omitted() -> None:
    payload = _legacy_transcript_payload()

    transcript = Transcript.model_validate_json(json.dumps(payload))

    assert transcript.speaker_overlaps == ()
    assert transcript.segments[0].text == "привет"


@pytest.mark.unit
def test_transcript_round_trips_when_speaker_overlaps_are_present() -> None:
    transcript = Transcript(
        language="ru",
        duration_ms=620_000,
        segments=(
            TranscriptSegment(
                id="0:1",
                speaker="0:A",
                text="привет",
                started_ms=0,
                ended_ms=500,
            ),
        ),
        speaker_scope="chunk",
        speaker_overlaps=(_speaker_overlap(),),
    )

    restored = Transcript.model_validate_json(transcript.model_dump_json())

    assert restored == transcript
    assert restored.speaker_overlaps == transcript.speaker_overlaps


@pytest.mark.unit
def test_stored_recognition_response_loads_when_nested_transcript_omits_speaker_overlaps() -> None:
    legacy = {
        "callId": str(CALL_ID),
        "jobId": str(JOB_ID),
        "sourceKey": SOURCE_KEY,
        "transcript": _legacy_transcript_payload(),
        "model": "whisper-1",
        "providerRequestId": "req-legacy",
    }

    stored = StoredRecognitionResponse.model_validate_json(json.dumps(legacy))

    assert stored.call_id == CALL_ID
    assert stored.transcript.speaker_overlaps == ()
    assert stored.result is stored.transcript
    assert stored.transcript.segments[0].text == "привет"


@pytest.mark.unit
@pytest.mark.parametrize("field", _NUMERIC_OVERLAP_FIELDS)
def test_chunk_speaker_overlap_rejects_value_when_numeric_field_is_negative(field: str) -> None:
    payload = _valid_overlap_payload()
    payload[field] = -1

    with pytest.raises(ValidationError):
        ChunkSpeakerOverlap.model_validate(payload)
