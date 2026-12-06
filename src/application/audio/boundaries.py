from itertools import pairwise

from .dtos import SpeechInterval


def find_speech_boundaries(intervals: tuple[SpeechInterval, ...], *, min_gap_ms: int = 300) -> tuple[int, ...]:
    """Возвращает середины пауз между участками речи."""
    return tuple(
        (left.end_ms + right.start_ms) // 2
        for left, right in pairwise(intervals)
        if right.start_ms - left.end_ms >= min_gap_ms
    )


__all__ = ["find_speech_boundaries"]
