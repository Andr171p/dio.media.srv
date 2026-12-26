"""Guarantees audio chunk planning covers duration without accepted-range gaps or overlaps.

Overlap expands each chunk's audio window around the accepted range. If the
planner ignores config.overlap_ms, neighboring chunks lose the context needed
for speaker matching.
"""

from __future__ import annotations

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from src.application.audio.config import AudioChunkingConfig
from src.application.audio.planner import plan_audio_chunks


def _config() -> AudioChunkingConfig:
    return AudioChunkingConfig()


def _assert_accepted_coverage(chunks: tuple, duration_ms: int) -> None:
    assert chunks, "expected at least one chunk"
    assert chunks[0].accepted_start_ms == 0
    assert chunks[-1].accepted_end_ms == duration_ms

    for index, chunk in enumerate(chunks):
        assert chunk.index == index
        assert chunk.accepted_duration_ms > 0

        if index > 0:
            previous = chunks[index - 1]
            assert previous.accepted_end_ms == chunk.accepted_start_ms


@pytest.mark.unit
def test_plan_single_chunk_when_duration_within_max() -> None:
    duration_ms = 60_000
    chunks = plan_audio_chunks(duration_ms=duration_ms, boundaries=(), config=_config())

    _assert_accepted_coverage(chunks, duration_ms)
    assert len(chunks) == 1


@pytest.mark.unit
def test_plan_respects_boundary_near_target() -> None:
    config = _config()
    duration_ms = config.max_duration_ms * 2 + 10_000
    boundary = config.target_duration_ms + 5_000

    chunks = plan_audio_chunks(duration_ms=duration_ms, boundaries=(boundary,), config=config)

    _assert_accepted_coverage(chunks, duration_ms)
    assert any(chunk.accepted_end_ms == boundary for chunk in chunks[:-1])


@pytest.mark.unit
def test_plan_rejects_negative_duration() -> None:
    with pytest.raises(ValueError, match="duration_ms"):
        plan_audio_chunks(duration_ms=-1, boundaries=(), config=_config())


@pytest.mark.unit
def test_neighboring_chunks_share_twenty_seconds_when_overlap_ms_is_10000() -> None:
    config = AudioChunkingConfig(
        target_duration_ms=300_000,
        min_duration_ms=120_000,
        max_duration_ms=600_000,
        boundary_search_ms=15_000,
        overlap_ms=10_000,
    )
    duration_ms = 700_000

    chunks = plan_audio_chunks(duration_ms=duration_ms, boundaries=(), config=config)

    _assert_accepted_coverage(chunks, duration_ms)
    assert len(chunks) == 2
    assert chunks[0].start_ms == 0
    left, right = chunks
    shared_ms = min(left.end_ms, right.end_ms) - max(left.start_ms, right.start_ms)
    assert shared_ms == 20_000


@pytest.mark.unit
@given(duration_ms=st.integers(min_value=1, max_value=1_000_000))
@settings(max_examples=50, deadline=None)
def test_accepted_ranges_cover_full_duration_without_gaps(duration_ms: int) -> None:
    chunks = plan_audio_chunks(duration_ms=duration_ms, boundaries=(), config=_config())
    _assert_accepted_coverage(chunks, duration_ms)


@pytest.mark.unit
@given(duration_ms=st.integers(min_value=1, max_value=1_000_000))
@settings(max_examples=50, deadline=None)
def test_accepted_ranges_do_not_overlap(duration_ms: int) -> None:
    chunks = plan_audio_chunks(duration_ms=duration_ms, boundaries=(), config=_config())

    for index in range(1, len(chunks)):
        assert chunks[index - 1].accepted_end_ms <= chunks[index].accepted_start_ms


@pytest.mark.unit
@given(duration_ms=st.integers(min_value=1, max_value=1_000_000))
@settings(max_examples=50, deadline=None)
def test_chunks_advance_monotonically(duration_ms: int) -> None:
    chunks = plan_audio_chunks(duration_ms=duration_ms, boundaries=(), config=_config())

    for index in range(1, len(chunks)):
        assert chunks[index].accepted_start_ms > chunks[index - 1].accepted_start_ms
