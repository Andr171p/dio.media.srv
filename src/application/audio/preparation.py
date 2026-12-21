from dataclasses import dataclass
from pathlib import Path

from anyio import CapacityLimiter, TemporaryDirectory, create_task_group
from anyio import Path as AsyncPath
from ddf.application.storage import ObjectStorage, download_to, upload_file

from .config import AudioChunkingConfig
from .dtos import AudioChunk, AudioPreparationSource, PreparedAudio
from .exceptions import AudioChunkLimitError, AudioDurationLimitError, InvalidAudioDurationError
from .planner import plan_audio_chunks
from .processor import AudioProcessor
from .vad import VoiceActivityDetector


@dataclass(frozen=True, slots=True)
class AudioNormalizationOptions:
    sample_rate: int = 16_000
    channels: int | None = None


@dataclass(frozen=True, slots=True)
class AudioPreparationLimits:
    max_duration_ms: int
    max_chunks: int = 256
    max_source_bytes: int | None = None


async def prepare_audio(
    audio: AudioPreparationSource,
    *,
    storage: ObjectStorage,
    processor: AudioProcessor,
    vad: VoiceActivityDetector,
    limits: AudioPreparationLimits,
    normalization: AudioNormalizationOptions = AudioNormalizationOptions(),
    chunking: AudioChunkingConfig | None = None,
) -> PreparedAudio:
    """Подготавливает аудио для дальнейшей обработки."""

    if limits.max_duration_ms <= 0 or limits.max_chunks <= 0:
        raise ValueError("Invalid preparation limits")

    async with TemporaryDirectory(prefix="media-audio-") as directory:
        workspace = Path(directory)

        source = workspace / "source"
        normalized = workspace / "normalized.wav"

        await download_to(
            storage,
            audio.source_key,
            source,
            version_id=audio.source_version_id,
            max_bytes=limits.max_source_bytes,
        )

        source_info = await processor.probe(source)

        if source_info.duration_ms <= 0:
            raise InvalidAudioDurationError(source_info.duration_ms)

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

        chunks = await _plan_chunks(normalized, duration_ms=info.duration_ms, chunking=chunking, vad=vad)

        if len(chunks) > limits.max_chunks:
            raise AudioChunkLimitError(len(chunks))

        prepared = PreparedAudio(
            info=info,
            storage_prefix=audio.storage_prefix.rstrip("/") + "/",
            chunks=chunks,
        )

        await _upload_chunks(normalized, workspace, prepared, processor=processor, storage=storage)

        return prepared


async def _plan_chunks(
    audio: Path,
    *,
    duration_ms: int,
    chunking: AudioChunkingConfig | None,
    vad: VoiceActivityDetector,
) -> tuple[AudioChunk, ...]:
    if chunking is None or duration_ms <= chunking.max_duration_ms:
        return (
            AudioChunk(
                index=0,
                start_ms=0,
                end_ms=duration_ms,
                accepted_start_ms=0,
                accepted_end_ms=duration_ms,
            ),
        )

    boundaries = await vad.detect(audio)

    return plan_audio_chunks(duration_ms=duration_ms, boundaries=boundaries, config=chunking)


async def _upload_chunks(
    normalized: Path,
    workspace: Path,
    prepared: PreparedAudio,
    *,
    processor: AudioProcessor,
    storage: ObjectStorage,
) -> None:  # Тут нужно замерить и мб параллелизм через ``_upload_chunks_parallel``.
    if len(prepared.chunks) == 1:
        chunk = prepared.chunks[0]

        # Вся нормализованная запись уже является чанком.
        await upload_file(storage, normalized, prepared.chunk_key(chunk.index), "audio/wav")
        return

    for chunk in prepared.chunks:
        target = workspace / f"{chunk.index:06d}.wav"

        await processor.extract(normalized, target, chunk)

        await upload_file(storage, target, prepared.chunk_key(chunk.index), "audio/wav")

        await AsyncPath(target).unlink()


async def _upload_chunks_parallel(
    normalized: Path,
    workspace: Path,
    prepared: PreparedAudio,
    *,
    processor: AudioProcessor,
    storage: ObjectStorage,
    concurrency: int = 2,
) -> None:
    limiter = CapacityLimiter(concurrency)

    async def upload_chunk(chunk: AudioChunk) -> None:
        async with limiter:
            target = workspace / f"{chunk.index:06d}.wav"

            await processor.extract(normalized, target, chunk)

            await upload_file(storage, target, prepared.chunk_key(chunk.index), "audio/wav")

            await AsyncPath(target).unlink()

    async with create_task_group() as group:
        for chunk in prepared.chunks:
            # noinspection PyAsyncCall
            group.start_soon(upload_chunk, chunk)


__all__ = ["AudioNormalizationOptions", "AudioPreparationLimits", "prepare_audio"]
