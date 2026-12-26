"""Пересечение локальных спикеров в overlap-зоне соседних чанков."""

from __future__ import annotations

import re
from collections import defaultdict
from collections.abc import Sequence
from dataclasses import dataclass

from src.application.audio import AudioChunk

from .dtos import ChunkSpeakerOverlap, TranscriptSegment

_WORD_NORM_RE = re.compile(r"\W+", flags=re.UNICODE)


@dataclass(frozen=True, slots=True)
class _TimedSpeakerWord:
    speaker: str
    start_ms: int
    end_ms: int
    norm_text: str


def compute_chunk_speaker_overlaps(
    prepared: Sequence[tuple[AudioChunk, Sequence[TranscriptSegment]]],
    *,
    offset_ms: int = 0,
) -> tuple[ChunkSpeakerOverlap, ...]:
    """Считает пересечения спикеров на стыках соседних чанков.

    Сегменты должны быть уже сдвинуты в шкалу записи и с неймспейсом спикеров,
    но ещё не обрезаны по accepted-range.
    """

    extracted = tuple((chunk, _extract_chunk_speaker_words(segments)) for chunk, segments in prepared)
    overlaps: list[ChunkSpeakerOverlap] = []

    for index in range(len(extracted) - 1):
        left_chunk, left_words = extracted[index]
        right_chunk, right_words = extracted[index + 1]

        overlaps.extend(
            _compute_boundary_overlaps(
                left_chunk,
                left_words,
                right_chunk,
                right_words,
                offset_ms=offset_ms,
            ),
        )

    return tuple(overlaps)


def _norm_token(text: str) -> str:
    return _WORD_NORM_RE.sub("", text.lower())


def _extract_chunk_speaker_words(segments: Sequence[TranscriptSegment]) -> tuple[_TimedSpeakerWord, ...]:
    items: list[_TimedSpeakerWord] = []

    for segment in segments:
        if segment.speaker is None or not segment.words:
            continue

        items.extend(
            _TimedSpeakerWord(
                speaker=segment.speaker,
                start_ms=word.started_ms,
                end_ms=word.ended_ms,
                norm_text=_norm_token(word.text),
            )
            for word in segment.words
            if word.ended_ms > word.started_ms
        )

    items.sort(key=lambda item: (item.start_ms, item.end_ms))
    return tuple(items)


def _clip_ms(start_ms: int, end_ms: int, zone_start: int, zone_end: int) -> int:
    return max(0, min(end_ms, zone_end) - max(start_ms, zone_start))


def _zone_words(
    words: Sequence[_TimedSpeakerWord],
    *,
    zone_start: int,
    zone_end: int,
) -> tuple[_TimedSpeakerWord, ...]:
    return tuple(word for word in words if word.end_ms > zone_start and word.start_ms < zone_end)


def _speaker_zone_totals(
    words: Sequence[_TimedSpeakerWord],
    *,
    zone_start: int,
    zone_end: int,
) -> dict[str, int]:
    totals: dict[str, int] = defaultdict(int)

    for word in words:
        totals[word.speaker] += _clip_ms(word.start_ms, word.end_ms, zone_start, zone_end)

    return totals


def _accumulate_pair_stats(
    left_words: Sequence[_TimedSpeakerWord],
    right_words: Sequence[_TimedSpeakerWord],
    *,
    zone_start: int,
    zone_end: int,
) -> tuple[dict[tuple[str, str], int], dict[tuple[str, str], int]]:
    pair_overlap_ms: dict[tuple[str, str], int] = defaultdict(int)
    pair_matched_words: dict[tuple[str, str], int] = defaultdict(int)
    right_index = 0

    for left in left_words:
        left_start = max(left.start_ms, zone_start)
        left_end = min(left.end_ms, zone_end)

        while right_index < len(right_words) and right_words[right_index].end_ms <= left_start:
            right_index += 1

        cursor = right_index

        while cursor < len(right_words) and right_words[cursor].start_ms < left_end:
            right = right_words[cursor]
            intersection = min(left_end, right.end_ms, zone_end) - max(left_start, right.start_ms, zone_start)

            if intersection > 0:
                key = (left.speaker, right.speaker)
                pair_overlap_ms[key] += intersection

                if left.norm_text and left.norm_text == right.norm_text:
                    pair_matched_words[key] += 1

            cursor += 1

    return pair_overlap_ms, pair_matched_words


def _compute_boundary_overlaps(
    left_chunk: AudioChunk,
    left_words: Sequence[_TimedSpeakerWord],
    right_chunk: AudioChunk,
    right_words: Sequence[_TimedSpeakerWord],
    *,
    offset_ms: int,
) -> list[ChunkSpeakerOverlap]:
    zone_start = max(left_chunk.start_ms, right_chunk.start_ms)
    zone_end = min(left_chunk.end_ms, right_chunk.end_ms)

    if zone_end <= zone_start:
        return []

    left_zone_words = _zone_words(left_words, zone_start=zone_start, zone_end=zone_end)
    right_zone_words = _zone_words(right_words, zone_start=zone_start, zone_end=zone_end)

    if not left_zone_words or not right_zone_words:
        return []

    left_totals = _speaker_zone_totals(left_zone_words, zone_start=zone_start, zone_end=zone_end)
    right_totals = _speaker_zone_totals(right_zone_words, zone_start=zone_start, zone_end=zone_end)
    pair_overlap_ms, pair_matched_words = _accumulate_pair_stats(
        left_zone_words,
        right_zone_words,
        zone_start=zone_start,
        zone_end=zone_end,
    )

    return [
        ChunkSpeakerOverlap(
            left_chunk_index=left_chunk.index,
            right_chunk_index=right_chunk.index,
            zone_start_ms=zone_start + offset_ms,
            zone_end_ms=zone_end + offset_ms,
            left_speaker=left_speaker,
            right_speaker=right_speaker,
            overlap_ms=overlap_ms,
            left_zone_ms=left_totals[left_speaker],
            right_zone_ms=right_totals[right_speaker],
            matched_words=pair_matched_words[left_speaker, right_speaker],
        )
        for (left_speaker, right_speaker), overlap_ms in sorted(pair_overlap_ms.items())
    ]


__all__ = ["compute_chunk_speaker_overlaps"]
