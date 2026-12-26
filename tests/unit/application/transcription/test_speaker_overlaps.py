"""Guarantees speaker-overlap statistics on merged chunk transcripts.

If these fail, local speakers can be linked from the wrong audio, overlap
evidence can disappear after midpoint trim, or zone times can drift from
the published timeline.
"""

from __future__ import annotations

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from src.application.audio.dtos import AudioChunk
from src.application.transcription.dtos import Transcript, TranscriptionSpec, TranscriptSegment, TranscriptWord
from src.application.transcription.merging import merge_chunk_transcripts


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


def _word(*, text: str, started_ms: int, ended_ms: int) -> TranscriptWord:
    return TranscriptWord(text=text, started_ms=started_ms, ended_ms=ended_ms)


def _segment(
    *,
    words: tuple[TranscriptWord, ...],
    speaker: str | None = None,
    seg_id: str = "s1",
) -> TranscriptSegment:
    return TranscriptSegment(
        id=seg_id,
        speaker=speaker,
        text=" ".join(word.text for word in words),
        started_ms=words[0].started_ms,
        ended_ms=words[-1].ended_ms,
        words=words,
    )


def _transcript(*, duration_ms: int, segments: tuple[TranscriptSegment, ...]) -> Transcript:
    return Transcript(language="en", duration_ms=duration_ms, segments=segments)


def _diarized_spec() -> TranscriptionSpec:
    return TranscriptionSpec(diarization=True, word_timestamps=True)


def _adjacent_overlap_chunks(*, duration_ms: int, boundary_ms: int, overlap_ms: int) -> tuple[AudioChunk, AudioChunk]:
    return (
        _chunk(
            index=0,
            accepted_start=0,
            accepted_end=boundary_ms,
            duration_ms=duration_ms,
            overlap_ms=overlap_ms,
        ),
        _chunk(
            index=1,
            accepted_start=boundary_ms,
            accepted_end=duration_ms,
            duration_ms=duration_ms,
            overlap_ms=overlap_ms,
        ),
    )


def _published_word_texts(transcript: Transcript) -> tuple[str, ...]:
    return tuple(word.text for segment in transcript.segments for word in (segment.words or ()))


@pytest.mark.unit
def test_overlap_row_records_namespaced_speakers_when_same_utterance_in_shared_zone() -> None:
    duration_ms = 10_000
    boundary_ms = 5_000
    overlap_ms = 1_000
    chunk0, chunk1 = _adjacent_overlap_chunks(
        duration_ms=duration_ms,
        boundary_ms=boundary_ms,
        overlap_ms=overlap_ms,
    )
    left_word = _word(text="hello", started_ms=4500, ended_ms=4700)
    right_word = _word(text="hello", started_ms=500, ended_ms=700)

    merged = merge_chunk_transcripts(
        [
            (
                chunk0,
                _transcript(duration_ms=chunk0.duration_ms, segments=(_segment(words=(left_word,), speaker="A"),)),
            ),
            (
                chunk1,
                _transcript(duration_ms=chunk1.duration_ms, segments=(_segment(words=(right_word,), speaker="A"),)),
            ),
        ],
        spec=_diarized_spec(),
        duration_ms=duration_ms,
    )

    assert len(merged.speaker_overlaps) == 1
    overlap = merged.speaker_overlaps[0]
    assert overlap.left_speaker == "0:A"
    assert overlap.right_speaker == "1:A"
    assert overlap.overlap_ms == 200
    assert overlap.matched_words == 1
    assert overlap.left_zone_ms == 200
    assert overlap.right_zone_ms == 200
    assert overlap.zone_start_ms == max(chunk0.start_ms, chunk1.start_ms)
    assert overlap.zone_end_ms == min(chunk0.end_ms, chunk1.end_ms)
    assert overlap.left_chunk_index == 0
    assert overlap.right_chunk_index == 1


@pytest.mark.unit
def test_overlap_stats_use_pre_trim_words_when_right_chunk_drops_shared_word() -> None:
    duration_ms = 10_000
    chunk0, chunk1 = _adjacent_overlap_chunks(duration_ms=duration_ms, boundary_ms=5_000, overlap_ms=1_000)
    shared_left = _word(text="shared", started_ms=4400, ended_ms=4600)
    shared_right = _word(text="shared", started_ms=400, ended_ms=600)
    right_tail = _word(text="tail", started_ms=3000, ended_ms=3200)

    merged = merge_chunk_transcripts(
        [
            (
                chunk0,
                _transcript(duration_ms=chunk0.duration_ms, segments=(_segment(words=(shared_left,), speaker="A"),)),
            ),
            (
                chunk1,
                _transcript(
                    duration_ms=chunk1.duration_ms,
                    segments=(_segment(words=(shared_right, right_tail), speaker="A"),),
                ),
            ),
        ],
        spec=_diarized_spec(),
        duration_ms=duration_ms,
    )

    left_words = tuple(
        word.text for segment in merged.segments if segment.id.startswith("0:") for word in (segment.words or ())
    )
    right_words = tuple(
        word.text for segment in merged.segments if segment.id.startswith("1:") for word in (segment.words or ())
    )
    assert "shared" in left_words
    assert "shared" not in right_words
    assert "tail" in right_words
    assert len(merged.speaker_overlaps) == 1
    assert merged.speaker_overlaps[0].matched_words == 1
    assert merged.speaker_overlaps[0].overlap_ms == 200


@pytest.mark.unit
def test_merge_trims_published_words_by_midpoint_when_diarization_enabled() -> None:
    duration_ms = 2000
    chunk0 = AudioChunk(index=0, start_ms=0, end_ms=1200, accepted_start_ms=0, accepted_end_ms=1000)
    chunk1 = AudioChunk(index=1, start_ms=900, end_ms=duration_ms, accepted_start_ms=1000, accepted_end_ms=duration_ms)
    left_words = (
        _word(text="keep", started_ms=100, ended_ms=300),
        _word(text="drop", started_ms=1100, ended_ms=1150),
    )
    right_words = (_word(text="tail", started_ms=50, ended_ms=150),)

    merged = merge_chunk_transcripts(
        [
            (chunk0, _transcript(duration_ms=chunk0.duration_ms, segments=(_segment(words=left_words, speaker="A"),))),
            (
                chunk1,
                _transcript(duration_ms=chunk1.duration_ms, segments=(_segment(words=right_words, speaker="B"),)),
            ),
        ],
        spec=_diarized_spec(),
        duration_ms=duration_ms,
    )

    first_chunk_segments = [segment for segment in merged.segments if segment.id.startswith("0:")]
    assert len(first_chunk_segments) == 1
    assert len(first_chunk_segments[0].words or ()) == 1
    assert first_chunk_segments[0].words[0].text == "keep"  # type: ignore[index]
    assert merged.speaker_scope == "chunk"


@pytest.mark.unit
def test_overlap_rows_cover_all_speaker_pairs_when_two_speakers_on_each_side() -> None:
    duration_ms = 10_000
    chunk0, chunk1 = _adjacent_overlap_chunks(duration_ms=duration_ms, boundary_ms=5_000, overlap_ms=1_000)
    left_segments = (
        _segment(words=(_word(text="left-a", started_ms=4500, ended_ms=4700),), speaker="A", seg_id="a"),
        _segment(words=(_word(text="left-b", started_ms=4500, ended_ms=4700),), speaker="B", seg_id="b"),
    )
    right_segments = (
        _segment(words=(_word(text="right-c", started_ms=500, ended_ms=700),), speaker="C", seg_id="c"),
        _segment(words=(_word(text="right-d", started_ms=500, ended_ms=700),), speaker="D", seg_id="d"),
    )

    merged = merge_chunk_transcripts(
        [
            (chunk0, _transcript(duration_ms=chunk0.duration_ms, segments=left_segments)),
            (chunk1, _transcript(duration_ms=chunk1.duration_ms, segments=right_segments)),
        ],
        spec=_diarized_spec(),
        duration_ms=duration_ms,
    )

    pairs = {(row.left_speaker, row.right_speaker) for row in merged.speaker_overlaps}
    assert pairs == {("0:A", "1:C"), ("0:A", "1:D"), ("0:B", "1:C"), ("0:B", "1:D")}
    assert all(row.overlap_ms > 0 for row in merged.speaker_overlaps)


@pytest.mark.unit
def test_matched_words_is_zero_when_overlapping_speech_has_different_text() -> None:
    duration_ms = 10_000
    chunk0, chunk1 = _adjacent_overlap_chunks(duration_ms=duration_ms, boundary_ms=5_000, overlap_ms=1_000)

    merged = merge_chunk_transcripts(
        [
            (
                chunk0,
                _transcript(
                    duration_ms=chunk0.duration_ms,
                    segments=(_segment(words=(_word(text="alpha", started_ms=4500, ended_ms=4700),), speaker="A"),),
                ),
            ),
            (
                chunk1,
                _transcript(
                    duration_ms=chunk1.duration_ms,
                    segments=(_segment(words=(_word(text="bravo", started_ms=500, ended_ms=700),), speaker="B"),),
                ),
            ),
        ],
        spec=_diarized_spec(),
        duration_ms=duration_ms,
    )

    assert len(merged.speaker_overlaps) == 1
    assert merged.speaker_overlaps[0].overlap_ms > 0
    assert merged.speaker_overlaps[0].matched_words == 0


@pytest.mark.unit
def test_matched_words_ignore_case_and_punctuation_when_text_is_the_same() -> None:
    duration_ms = 10_000
    chunk0, chunk1 = _adjacent_overlap_chunks(duration_ms=duration_ms, boundary_ms=5_000, overlap_ms=1_000)

    merged = merge_chunk_transcripts(
        [
            (
                chunk0,
                _transcript(
                    duration_ms=chunk0.duration_ms,
                    segments=(_segment(words=(_word(text="Привет,", started_ms=4500, ended_ms=4700),), speaker="A"),),
                ),
            ),
            (
                chunk1,
                _transcript(
                    duration_ms=chunk1.duration_ms,
                    segments=(_segment(words=(_word(text="привет", started_ms=500, ended_ms=700),), speaker="B"),),
                ),
            ),
        ],
        spec=_diarized_spec(),
        duration_ms=duration_ms,
    )

    assert len(merged.speaker_overlaps) == 1
    assert merged.speaker_overlaps[0].matched_words >= 1


@pytest.mark.unit
def test_speaker_overlaps_empty_when_short_overlap_has_pause_at_boundary() -> None:
    duration_ms = 10_000
    overlap_ms = 200
    chunk0, chunk1 = _adjacent_overlap_chunks(
        duration_ms=duration_ms,
        boundary_ms=5_000,
        overlap_ms=overlap_ms,
    )
    left_word = _word(text="before", started_ms=4500, ended_ms=4700)
    right_word = _word(text="after", started_ms=500, ended_ms=700)

    merged = merge_chunk_transcripts(
        [
            (
                chunk0,
                _transcript(duration_ms=chunk0.duration_ms, segments=(_segment(words=(left_word,), speaker="A"),)),
            ),
            (
                chunk1,
                _transcript(duration_ms=chunk1.duration_ms, segments=(_segment(words=(right_word,), speaker="B"),)),
            ),
        ],
        spec=_diarized_spec(),
        duration_ms=duration_ms,
    )

    assert chunk0.end_ms - chunk1.start_ms == 400
    assert merged.speaker_overlaps == ()
    assert merged.speaker_scope == "chunk"
    assert _published_word_texts(merged) == ("before", "after")


@pytest.mark.unit
def test_speaker_overlaps_nonempty_when_wider_overlap_includes_same_speech() -> None:
    duration_ms = 10_000
    overlap_ms = 3_000
    chunk0, chunk1 = _adjacent_overlap_chunks(
        duration_ms=duration_ms,
        boundary_ms=5_000,
        overlap_ms=overlap_ms,
    )
    left_word = _word(text="bridge", started_ms=2500, ended_ms=2700)
    right_word = _word(text="bridge", started_ms=500, ended_ms=700)

    merged = merge_chunk_transcripts(
        [
            (
                chunk0,
                _transcript(duration_ms=chunk0.duration_ms, segments=(_segment(words=(left_word,), speaker="A"),)),
            ),
            (
                chunk1,
                _transcript(duration_ms=chunk1.duration_ms, segments=(_segment(words=(right_word,), speaker="A"),)),
            ),
        ],
        spec=_diarized_spec(),
        duration_ms=duration_ms,
    )

    assert chunk0.end_ms - chunk1.start_ms == 2 * overlap_ms
    assert merged.speaker_overlaps
    assert merged.speaker_overlaps[0].matched_words >= 1
    assert merged.speaker_overlaps[0].zone_start_ms == 2000
    assert merged.speaker_overlaps[0].zone_end_ms == 8000


@pytest.mark.unit
def test_speaker_overlaps_empty_when_diarization_disabled() -> None:
    duration_ms = 10_000
    chunk0, chunk1 = _adjacent_overlap_chunks(duration_ms=duration_ms, boundary_ms=5_000, overlap_ms=1_000)
    left_word = _word(text="hello", started_ms=4500, ended_ms=4700)
    right_word = _word(text="hello", started_ms=500, ended_ms=700)

    merged = merge_chunk_transcripts(
        [
            (
                chunk0,
                _transcript(duration_ms=chunk0.duration_ms, segments=(_segment(words=(left_word,), speaker="A"),)),
            ),
            (
                chunk1,
                _transcript(duration_ms=chunk1.duration_ms, segments=(_segment(words=(right_word,), speaker="A"),)),
            ),
        ],
        spec=TranscriptionSpec(diarization=False, word_timestamps=True),
        duration_ms=duration_ms,
    )

    assert merged.speaker_overlaps == ()
    assert merged.speaker_scope is None


@pytest.mark.unit
def test_speaker_overlaps_empty_when_single_chunk_diarization() -> None:
    duration_ms = 5_000
    chunk = _chunk(index=0, accepted_start=0, accepted_end=duration_ms, duration_ms=duration_ms)
    word = _word(text="hello", started_ms=100, ended_ms=400)

    merged = merge_chunk_transcripts(
        [(chunk, _transcript(duration_ms=chunk.duration_ms, segments=(_segment(words=(word,), speaker="A"),)))],
        spec=_diarized_spec(),
        duration_ms=duration_ms,
    )

    assert merged.speaker_overlaps == ()
    assert merged.speaker_scope == "recording"
    assert merged.segments[0].speaker == "A"


@pytest.mark.unit
def test_speaker_overlaps_empty_when_overlap_zone_has_no_speech() -> None:
    duration_ms = 10_000
    chunk0, chunk1 = _adjacent_overlap_chunks(duration_ms=duration_ms, boundary_ms=5_000, overlap_ms=1_000)
    left_word = _word(text="early", started_ms=100, ended_ms=300)
    right_word = _word(text="late", started_ms=2200, ended_ms=2400)

    merged = merge_chunk_transcripts(
        [
            (
                chunk0,
                _transcript(duration_ms=chunk0.duration_ms, segments=(_segment(words=(left_word,), speaker="A"),)),
            ),
            (
                chunk1,
                _transcript(duration_ms=chunk1.duration_ms, segments=(_segment(words=(right_word,), speaker="B"),)),
            ),
        ],
        spec=_diarized_spec(),
        duration_ms=duration_ms,
    )

    assert merged.speaker_overlaps == ()
    assert merged.speaker_scope == "chunk"
    assert _published_word_texts(merged) == ("early", "late")


@pytest.mark.unit
def test_speaker_overlaps_only_adjacent_pairs_when_three_chunks() -> None:
    duration_ms = 30_000
    overlap_ms = 1_000
    chunk0 = _chunk(index=0, accepted_start=0, accepted_end=10_000, duration_ms=duration_ms, overlap_ms=overlap_ms)
    chunk1 = _chunk(
        index=1,
        accepted_start=10_000,
        accepted_end=20_000,
        duration_ms=duration_ms,
        overlap_ms=overlap_ms,
    )
    chunk2 = _chunk(
        index=2,
        accepted_start=20_000,
        accepted_end=duration_ms,
        duration_ms=duration_ms,
        overlap_ms=overlap_ms,
    )

    merged = merge_chunk_transcripts(
        [
            (
                chunk0,
                _transcript(
                    duration_ms=chunk0.duration_ms,
                    segments=(_segment(words=(_word(text="one", started_ms=9500, ended_ms=9700),), speaker="A"),),
                ),
            ),
            (
                chunk1,
                _transcript(
                    duration_ms=chunk1.duration_ms,
                    segments=(
                        _segment(
                            words=(
                                _word(text="one", started_ms=500, ended_ms=700),
                                _word(text="two", started_ms=10_500, ended_ms=10_700),
                            ),
                            speaker="B",
                        ),
                    ),
                ),
            ),
            (
                chunk2,
                _transcript(
                    duration_ms=chunk2.duration_ms,
                    segments=(_segment(words=(_word(text="two", started_ms=500, ended_ms=700),), speaker="C"),),
                ),
            ),
        ],
        spec=_diarized_spec(),
        duration_ms=duration_ms,
    )

    pairs = {(row.left_chunk_index, row.right_chunk_index) for row in merged.speaker_overlaps}
    assert chunk0.end_ms < chunk2.start_ms
    assert pairs == {(0, 1), (1, 2)}
    assert all(row.overlap_ms > 0 for row in merged.speaker_overlaps)


@pytest.mark.unit
def test_overlap_zone_bounds_shift_with_offset_ms_when_merge_offset_applied() -> None:
    duration_ms = 10_000
    offset_ms = 2_500
    chunk0, chunk1 = _adjacent_overlap_chunks(duration_ms=duration_ms, boundary_ms=5_000, overlap_ms=1_000)
    transcripts = [
        (
            chunk0,
            _transcript(
                duration_ms=chunk0.duration_ms,
                segments=(_segment(words=(_word(text="hello", started_ms=4500, ended_ms=4700),), speaker="A"),),
            ),
        ),
        (
            chunk1,
            _transcript(
                duration_ms=chunk1.duration_ms,
                segments=(_segment(words=(_word(text="hello", started_ms=500, ended_ms=700),), speaker="A"),),
            ),
        ),
    ]

    without_offset = merge_chunk_transcripts(transcripts, spec=_diarized_spec(), duration_ms=duration_ms)
    with_offset = merge_chunk_transcripts(
        transcripts,
        spec=_diarized_spec(),
        duration_ms=duration_ms,
        offset_ms=offset_ms,
    )

    assert with_offset.speaker_overlaps[0].zone_start_ms == without_offset.speaker_overlaps[0].zone_start_ms + offset_ms
    assert with_offset.speaker_overlaps[0].zone_end_ms == without_offset.speaker_overlaps[0].zone_end_ms + offset_ms
    assert with_offset.segments[0].started_ms == without_offset.segments[0].started_ms + offset_ms  # type: ignore[operator]


@pytest.mark.unit
def test_zone_ms_uses_clipped_duration_when_word_straddles_zone_edge() -> None:
    duration_ms = 10_000
    chunk0, chunk1 = _adjacent_overlap_chunks(duration_ms=duration_ms, boundary_ms=5_000, overlap_ms=1_000)
    left_word = _word(text="span", started_ms=3500, ended_ms=4500)
    right_word = _word(text="span", started_ms=300, ended_ms=2500)

    merged = merge_chunk_transcripts(
        [
            (
                chunk0,
                _transcript(duration_ms=chunk0.duration_ms, segments=(_segment(words=(left_word,), speaker="A"),)),
            ),
            (
                chunk1,
                _transcript(duration_ms=chunk1.duration_ms, segments=(_segment(words=(right_word,), speaker="B"),)),
            ),
        ],
        spec=_diarized_spec(),
        duration_ms=duration_ms,
    )

    assert len(merged.speaker_overlaps) == 1
    overlap = merged.speaker_overlaps[0]
    assert overlap.left_zone_ms == 500
    assert overlap.right_zone_ms == 1700
    assert overlap.overlap_ms == 200
    assert overlap.matched_words == 1


@pytest.mark.unit
def test_overlap_indices_follow_chunk_order_when_input_list_is_unordered() -> None:
    duration_ms = 10_000
    chunk0, chunk1 = _adjacent_overlap_chunks(duration_ms=duration_ms, boundary_ms=5_000, overlap_ms=1_000)

    merged = merge_chunk_transcripts(
        [
            (
                chunk1,
                _transcript(
                    duration_ms=chunk1.duration_ms,
                    segments=(_segment(words=(_word(text="hello", started_ms=500, ended_ms=700),), speaker="B"),),
                ),
            ),
            (
                chunk0,
                _transcript(
                    duration_ms=chunk0.duration_ms,
                    segments=(_segment(words=(_word(text="hello", started_ms=4500, ended_ms=4700),), speaker="A"),),
                ),
            ),
        ],
        spec=_diarized_spec(),
        duration_ms=duration_ms,
    )

    assert len(merged.speaker_overlaps) == 1
    overlap = merged.speaker_overlaps[0]
    assert overlap.left_chunk_index == 0
    assert overlap.right_chunk_index == 1
    assert overlap.left_speaker == "0:A"
    assert overlap.right_speaker == "1:B"


@pytest.mark.unit
@given(
    boundary_ms=st.integers(min_value=3_000, max_value=7_000),
    extra_ms=st.integers(min_value=3_000, max_value=8_000),
    overlap_ms=st.integers(min_value=400, max_value=1_200),
    word_offset_ms=st.integers(min_value=0, max_value=200),
    word_duration_ms=st.integers(min_value=40, max_value=120),
)
@settings(max_examples=40, deadline=None)
def test_overlap_rows_are_adjacent_namespaced_when_diarized_chunks_overlap(
    boundary_ms: int,
    extra_ms: int,
    overlap_ms: int,
    word_offset_ms: int,
    word_duration_ms: int,
) -> None:
    duration_ms = boundary_ms + extra_ms
    chunk0, chunk1 = _adjacent_overlap_chunks(
        duration_ms=duration_ms,
        boundary_ms=boundary_ms,
        overlap_ms=overlap_ms,
    )
    zone_start = max(chunk0.start_ms, chunk1.start_ms)
    word_start = zone_start + 50 + word_offset_ms
    word_end = word_start + word_duration_ms
    left_word = _word(text="zone", started_ms=word_start, ended_ms=word_end)
    right_word = _word(
        text="zone",
        started_ms=word_start - chunk1.start_ms,
        ended_ms=word_end - chunk1.start_ms,
    )

    merged = merge_chunk_transcripts(
        [
            (
                chunk0,
                _transcript(duration_ms=chunk0.duration_ms, segments=(_segment(words=(left_word,), speaker="A"),)),
            ),
            (
                chunk1,
                _transcript(duration_ms=chunk1.duration_ms, segments=(_segment(words=(right_word,), speaker="B"),)),
            ),
        ],
        spec=_diarized_spec(),
        duration_ms=duration_ms,
    )

    assert merged.speaker_scope == "chunk"
    assert merged.speaker_overlaps
    for row in merged.speaker_overlaps:
        assert row.right_chunk_index == row.left_chunk_index + 1
        assert row.zone_end_ms > row.zone_start_ms
        assert row.overlap_ms > 0
        assert row.matched_words >= 1
        assert ":" in row.left_speaker
        assert ":" in row.right_speaker
