"""Guarantees chunk manifest validation and transcript merge semantics."""

from __future__ import annotations

import pytest

from src.application.audio.dtos import AudioChunk
from src.application.transcription.dtos import Transcript, TranscriptionSpec, TranscriptSegment, TranscriptWord
from src.application.transcription.merging import merge_chunk_transcripts, validate_chunks


def _chunk(
    *,
    index: int,
    accepted_start: int,
    accepted_end: int,
    duration_ms: int,
    overlap_ms: int = 0,
) -> AudioChunk:
    return AudioChunk(
        index=index,
        start_ms=max(0, accepted_start - overlap_ms),
        end_ms=min(duration_ms, accepted_end + overlap_ms),
        accepted_start_ms=accepted_start,
        accepted_end_ms=accepted_end,
    )


def _segment(
    *,
    seg_id: str = "s1",
    text: str = "hello world",
    started_ms: int = 0,
    ended_ms: int = 1000,
    words: tuple[TranscriptWord, ...] | None = None,
    speaker: str | None = None,
) -> TranscriptSegment:
    if words is None:
        words = (
            TranscriptWord(text="hello", started_ms=started_ms, ended_ms=started_ms + 400),
            TranscriptWord(text="world", started_ms=started_ms + 400, ended_ms=ended_ms),
        )
    return TranscriptSegment(
        id=seg_id,
        speaker=speaker,
        text=text,
        started_ms=started_ms,
        ended_ms=ended_ms,
        words=words,
    )


def _transcript(*, duration_ms: int, segments: tuple[TranscriptSegment, ...]) -> Transcript:
    return Transcript(language="en", duration_ms=duration_ms, segments=segments)


@pytest.mark.unit
def test_validate_chunks_single_chunk_full_coverage() -> None:
    duration_ms = 5000
    chunk = _chunk(index=0, accepted_start=0, accepted_end=duration_ms, duration_ms=duration_ms)

    validate_chunks((chunk,), duration_ms=duration_ms)


@pytest.mark.unit
def test_validate_chunks_rejects_missing_chunk_index() -> None:
    duration_ms = 5000
    chunks = (
        _chunk(index=0, accepted_start=0, accepted_end=2500, duration_ms=duration_ms),
        _chunk(index=2, accepted_start=2500, accepted_end=duration_ms, duration_ms=duration_ms),
    )

    with pytest.raises(ValueError, match="Unexpected chunk index"):
        validate_chunks(chunks, duration_ms=5000)


@pytest.mark.unit
def test_validate_chunks_rejects_non_contiguous_accepted_ranges() -> None:
    duration_ms = 5000
    chunks = (
        _chunk(index=0, accepted_start=0, accepted_end=2000, duration_ms=duration_ms),
        _chunk(index=1, accepted_start=2500, accepted_end=duration_ms, duration_ms=duration_ms),
    )

    with pytest.raises(ValueError, match="Non-contiguous"):
        validate_chunks(chunks, duration_ms=5000)


@pytest.mark.unit
def test_merge_single_chunk_no_speaker_namespace() -> None:
    duration_ms = 5000
    chunk = _chunk(index=0, accepted_start=0, accepted_end=duration_ms, duration_ms=duration_ms)
    segment = _segment(speaker="A")
    spec = TranscriptionSpec(diarization=True, word_timestamps=True)

    merged = merge_chunk_transcripts(
        [(chunk, _transcript(duration_ms=chunk.duration_ms, segments=(segment,)))],
        spec=spec,
        duration_ms=duration_ms,
    )

    assert merged.segments[0].speaker == "A"
    assert merged.speaker_scope == "recording"
    assert merged.speaker_overlaps == ()


@pytest.mark.unit
def test_merge_multiple_chunks_namespaces_speakers() -> None:
    duration_ms = 10_000
    chunk0 = _chunk(index=0, accepted_start=0, accepted_end=5000, duration_ms=duration_ms, overlap_ms=200)
    chunk1 = _chunk(index=1, accepted_start=5000, accepted_end=duration_ms, duration_ms=duration_ms, overlap_ms=200)
    spec = TranscriptionSpec(diarization=True, word_timestamps=True)

    merged = merge_chunk_transcripts(
        [
            (chunk1, _transcript(duration_ms=chunk1.duration_ms, segments=(_segment(speaker="B"),))),
            (chunk0, _transcript(duration_ms=chunk0.duration_ms, segments=(_segment(speaker="A"),))),
        ],
        spec=spec,
        duration_ms=duration_ms,
    )

    speakers = {segment.speaker for segment in merged.segments}
    assert speakers == {"0:A", "1:B"}
    assert merged.speaker_scope == "chunk"
    assert merged.speaker_overlaps == ()


@pytest.mark.unit
def test_merge_adjacent_chunks_without_overlap_or_words_shifts_segments() -> None:
    duration_ms = 10_000
    chunk0 = _chunk(index=0, accepted_start=0, accepted_end=6000, duration_ms=duration_ms)
    chunk1 = _chunk(index=1, accepted_start=6000, accepted_end=duration_ms, duration_ms=duration_ms)
    first = TranscriptSegment(id="0", speaker=None, text="первый", started_ms=500, ended_ms=5500)
    second = TranscriptSegment(id="0", speaker=None, text="второй", started_ms=200, ended_ms=3000)

    merged = merge_chunk_transcripts(
        [
            (chunk0, _transcript(duration_ms=chunk0.duration_ms, segments=(first,))),
            (chunk1, _transcript(duration_ms=chunk1.duration_ms, segments=(second,))),
        ],
        spec=TranscriptionSpec(),
        duration_ms=duration_ms,
    )

    assert [(s.id, s.text, s.started_ms, s.ended_ms) for s in merged.segments] == [
        ("0:0", "первый", 500, 5500),
        ("1:0", "второй", 6200, 9000),
    ]
    assert merged.speaker_overlaps == ()


@pytest.mark.unit
def test_merge_trims_words_by_midpoint_on_overlap() -> None:
    duration_ms = 2000
    chunk0 = AudioChunk(
        index=0,
        start_ms=0,
        end_ms=1200,
        accepted_start_ms=0,
        accepted_end_ms=1000,
    )
    chunk1 = AudioChunk(
        index=1,
        start_ms=900,
        end_ms=duration_ms,
        accepted_start_ms=1000,
        accepted_end_ms=duration_ms,
    )
    words = (
        TranscriptWord(text="keep", started_ms=100, ended_ms=300),
        TranscriptWord(text="drop", started_ms=1100, ended_ms=1150),
    )
    segment = _segment(words=words)
    spec = TranscriptionSpec(word_timestamps=True)

    chunk1_words = (TranscriptWord(text="tail", started_ms=50, ended_ms=150),)
    chunk1_segment = TranscriptSegment(
        id="s2",
        speaker=None,
        text="tail",
        started_ms=50,
        ended_ms=150,
        words=chunk1_words,
    )

    merged = merge_chunk_transcripts(
        [
            (chunk0, _transcript(duration_ms=chunk0.duration_ms, segments=(segment,))),
            (chunk1, _transcript(duration_ms=chunk1.duration_ms, segments=(chunk1_segment,))),
        ],
        spec=spec,
        duration_ms=duration_ms,
    )

    first_chunk_segments = [s for s in merged.segments if s.id.startswith("0:")]
    assert len(first_chunk_segments) == 1
    assert len(first_chunk_segments[0].words or ()) == 1
    assert first_chunk_segments[0].words[0].text == "keep"  # type: ignore[index]
    assert merged.speaker_overlaps == ()
