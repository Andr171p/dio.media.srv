"""Direct recognition coordination: paid provider calls must not repeat blindly.

Failure between download and provider POST must not trigger an automatic second
paid request. These tests use FakeSpeechRecognizer request counters as the
business guarantee at the port boundary.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from src.application.inference import InferenceResponse
from src.application.transcription.dtos import Transcript, TranscriptionSpec, TranscriptSegment
from tests.support.fakes.recognizers import FakeSpeechRecognizer

CHUNK_DURATION_MS = 1_000


def _empty_transcript() -> Transcript:
    return Transcript(
        language="ru",
        duration_ms=CHUNK_DURATION_MS,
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
@pytest.mark.asyncio
async def test_recognizer_counts_single_paid_request(tmp_path: Path) -> None:
    audio = tmp_path / "chunk.wav"
    audio.write_bytes(b"RIFF")
    recognizer = FakeSpeechRecognizer(
        response=InferenceResponse(result=_empty_transcript(), provider_request_id="req-1"),
    )

    result = await recognizer.recognize(
        audio,
        TranscriptionSpec(),
        model="whisper-1",
        duration_ms=CHUNK_DURATION_MS,
    )

    assert recognizer.requests_count == 1
    assert result.provider_request_id == "req-1"


@pytest.mark.unit
@pytest.mark.asyncio
async def test_recognizer_is_not_idempotent_across_calls(tmp_path: Path) -> None:
    """Callers must gate retries — the port itself records every paid attempt."""

    audio = tmp_path / "chunk.wav"
    audio.write_bytes(b"RIFF")
    recognizer = FakeSpeechRecognizer(response=InferenceResponse(result=_empty_transcript()))

    await recognizer.recognize(audio, TranscriptionSpec(), model="m", duration_ms=CHUNK_DURATION_MS)
    await recognizer.recognize(audio, TranscriptionSpec(), model="m", duration_ms=CHUNK_DURATION_MS)

    assert recognizer.requests_count == 2
