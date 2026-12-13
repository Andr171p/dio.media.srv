"""Guarantees transcription checkpoint JSON stays compatible across DTO renames.

A broken alias means recovery cannot read historical S3 objects or new writes
become unreadable to older consumers that expect ``transcript``.
"""

from __future__ import annotations

from decimal import Decimal
from uuid import uuid4

import pytest
from pydantic import BaseModel, ConfigDict, Field

from src.application.inference.dtos import StoredInferenceResponse
from src.application.inference.usage import Usage, UsageMetric
from src.application.transcription.dtos import StoredRecognitionResponse, Transcript, TranscriptSegment

CALL_ID = uuid4()
JOB_ID = uuid4()
SOURCE_KEY = "processing/job/chunk-0.wav"


def _transcript() -> Transcript:
    return Transcript(
        language="ru",
        duration_ms=1000,
        segments=(
            TranscriptSegment(
                id="1",
                speaker=None,
                text="привет",
                started_ms=0,
                ended_ms=500,
            ),
        ),
    )


@pytest.mark.unit
def test_legacy_transcript_json_deserializes() -> None:
    legacy = {
        "callId": str(CALL_ID),
        "jobId": str(JOB_ID),
        "sourceKey": SOURCE_KEY,
        "transcript": {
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
        },
        "model": "whisper-1",
        "providerRequestId": "req-legacy",
        "usage": {"metrics": {"total_tokens": "3"}},
    }

    import json

    stored = StoredRecognitionResponse.model_validate_json(json.dumps(legacy))

    assert stored.call_id == CALL_ID
    assert stored.transcript.segments[0].text == "привет"
    assert stored.result is stored.transcript
    assert stored.usage is not None
    assert stored.usage.metrics[UsageMetric.TOTAL_TOKENS] == Decimal(3)


@pytest.mark.unit
def test_new_checkpoint_is_readable_by_legacy_transcript_dto() -> None:
    stored = StoredRecognitionResponse(
        call_id=CALL_ID,
        job_id=JOB_ID,
        source_key=SOURCE_KEY,
        result=_transcript(),
        model="whisper-1",
        provider_request_id="req-new",
        usage=Usage(metrics={UsageMetric.TOTAL_TOKENS: Decimal(1)}),
    )
    payload = stored.model_dump_json(by_alias=True)

    class LegacyRecognitionCheckpoint(BaseModel):
        """Historical consumer shape that only knows ``transcript``."""

        model_config = ConfigDict(populate_by_name=True)

        call_id: object = Field(alias="callId")
        transcript: Transcript

    legacy = LegacyRecognitionCheckpoint.model_validate_json(payload)

    assert "transcript" in payload
    assert '"result"' not in payload
    assert legacy.transcript.segments[0].text == "привет"


@pytest.mark.unit
def test_generic_stored_inference_response_round_trip() -> None:
    class _Result(BaseModel):
        text: str

    stored = StoredInferenceResponse[_Result](
        call_id=CALL_ID,
        job_id=JOB_ID,
        source_key=SOURCE_KEY,
        result=_Result(text="ocr"),
        model="page",
    )
    restored = StoredInferenceResponse[_Result].model_validate_json(stored.model_dump_json(by_alias=True))

    assert restored == stored
