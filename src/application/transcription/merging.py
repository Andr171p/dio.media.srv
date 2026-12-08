from collections.abc import Sequence

from src.application.audio import AudioChunk

from .dtos import Transcript, TranscriptionSpec


def merge_chunk_transcripts(
    transcripts: Sequence[tuple[AudioChunk, Transcript]],
    *,
    spec: TranscriptionSpec,
    duration_ms: int,
) -> ...: ...


__all__ = ["merge_chunk_transcripts"]
