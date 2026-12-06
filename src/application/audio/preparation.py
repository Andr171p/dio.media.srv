from typing import Protocol

from dataclasses import dataclass
from pathlib import Path
from uuid import UUID, uuid4

from anyio import TemporaryDirectory

from .config import AudioChunkingConfig
from .dtos import AudioChunk, PreparedAudio
from .exceptions import AudioChunkLimitError, AudioDurationLimitError, InvalidAudioDurationError
from .planner import plan_audio_chunks
from .processor import AudioProcessor


class AudioStorage(Protocol):
    async def download_source(self, path: Path) -> None: ...

    async def upload_chunk(self, path: Path, key: str) -> None: ...


class SpeechBoundariesDetector(Protocol):
    async def detect(self, source: Path) -> tuple[int, ...]: ...


@dataclass(frozen=True, slots=True)
class AudioNormalizationOptions:
    sample_rate: int = 16_000
    channels: int | None = None


@dataclass(frozen=True, slots=True)
class AudioPreparationLimits:
    max_duration_ms: int
    max_chunks: int = 256


async def prepare_audio(
    job_id: UUID,
    *,
    storage: AudioStorage,
    processor: AudioProcessor,
    boundaries_detector: SpeechBoundariesDetector,
    limits: AudioPreparationLimits,
    normalization: AudioNormalizationOptions | None = None,
    chunking: AudioChunkingConfig | None = None,
) -> PreparedAudio:
    """"""

    if limits.max_duration_ms <= 0 or limits.max_chunks <= 0:
        raise ValueError("Invalid preparation limits")

    preparation_id = uuid4()

    prefix = f"processing/{job_id}/audio/{preparation_id}/"

    async with TemporaryDirectory(prefix="media-audio-") as temp_dir:
        workspace = Path(temp_dir)

        source = workspace / "source"
        normalized = workspace / "normalized.wav"

        await storage.download_source(source)
        source_info = await processor.probe(source)

        if source_info.duration_ms > limits.max_duration_ms:
            raise AudioDurationLimitError(source_info.duration_ms)

        await processor.normalize(
            source,
            normalized,
            sample_rate=normalization.sample_rate,
            channels=normalization.channels,
        )
        info = await processor.probe(normalized)

        if not 0 < info.duration_ms <= limits.max_duration_ms:
            raise InvalidAudioDurationError(info.duration_ms)

        if chunking is None:
            chunks = (
                AudioChunk(
                    index=0,
                    start_ms=0,
                    end_ms=info.duration_ms,
                    accepted_start_ms=0,
                    accepted_end_ms=info.duration_ms,
                ),
            )
        else:
            boundaries = (
                await boundaries_detector.detect(normalized)
                if info.duration_ms > chunking.max_duration_ms
                else ()
            )
            chunks = plan_audio_chunks(duration_ms=info.duration_ms, boundaries=boundaries, config=chunking)

        if len(chunks) > limits.max_chunks:
            raise AudioChunkLimitError(len(chunks))

        prepared = PreparedAudio(info=info, storage_prefix=prefix, chunks=chunks)

        for chunk in chunks:  # может параллельно?
            target = workspace / f"{chunk.index:06d}.flac"
            await processor.extract(normalized, target, chunk)
            await storage.upload_chunk(target, prepared.chunk_key(chunk.index))
            target.unlink()

    return prepared
