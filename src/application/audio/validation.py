from collections.abc import Sequence

from .dtos import AudioChunk


def validate_chunks(chunks: Sequence[AudioChunk], duration_ms: int) -> None:
    expected_start = 0

    if not chunks or duration_ms <= 0:
        raise ValueError("Invalid chunk manifest")

    for index, chunk in enumerate(chunks):
        if chunk.index != index:
            raise ValueError("Unexpected chunk index")

        if chunk.accepted_start_ms != expected_start:
            raise ValueError("Non-contiguous accepted ranges")

        if not (0 <= chunk.start_ms <= chunk.accepted_start_ms < chunk.accepted_end_ms <= chunk.end_ms <= duration_ms):
            raise ValueError("Invalid chunk boundaries")

        expected_start = chunk.accepted_end_ms

    if expected_start != duration_ms:
        raise ValueError("Incomplete audio coverage")


__all__ = ["validate_chunks"]
