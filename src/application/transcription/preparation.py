from collections.abc import Mapping
from uuid import UUID, uuid4

from ddf.application.storage import ObjectStorage

from src.application.audio import (
    AudioNormalizationOptions,
    AudioPreparationLimits,
    AudioPreparationSource,
    AudioProcessor,
    PreparedAudio,
    VoiceActivityDetector,
    prepare_audio,
)
from src.application.processing.exceptions import ProcessingNotRunningError
from src.domain.assets import Asset
from src.domain.processing import JsonObject, ProcessingJob, ProcessingStatus

from .config import TranscriptionConfig
from .dtos import PreparedRecognition, RecognitionTarget, TranscriptionSpec
from .exceptions import TranscriptionProviderUnavailableError
from .recognizer import AnySpeechRecognizer
from .routing import TranscriptionRoute, build_recognition_spec, resolve_transcription_route


def _storage_prefix_for(job_id: UUID) -> str:
    """Используется UUID V4 для защиты от перезаписи между перезапусками."""
    return f"processing/{job_id}/audio/{uuid4()}/"


def _build_recognition_targets(prepared: PreparedAudio) -> PreparedRecognition:
    return PreparedRecognition(
        duration_ms=prepared.info.duration_ms,
        targets=tuple(
            RecognitionTarget(object_key=prepared.chunk_key(chunk.index), chunk=chunk) for chunk in prepared.chunks
        ),
    )


def prepare_transcription(
    _asset: Asset,
    spec: TranscriptionSpec,
    *,
    config: TranscriptionConfig,
    recognizers: Mapping[str, AnySpeechRecognizer],
) -> JsonObject:
    route = resolve_transcription_route(spec, config)

    if (recognizer := recognizers.get(route.model.provider)) is None:
        raise TranscriptionProviderUnavailableError(route.model.provider)

    recognizer.validate(build_recognition_spec(spec, route), model=route.model.id)

    return route.model_dump(mode="json")


async def prepare_recognition_targets(
    job: ProcessingJob,
    *,
    source_key: str,
    processor: AudioProcessor,
    vad: VoiceActivityDetector,
    storage: ObjectStorage,
    limits: AudioPreparationLimits,
    source_version_id: str | None = None,
) -> PreparedRecognition:
    """Подготавливает аудио и возвращает ссылки на чанки."""

    if job.status != ProcessingStatus.RUNNING:
        raise ProcessingNotRunningError(job.id)

    route = TranscriptionRoute.model_validate(job.execution)

    prepared = await prepare_audio(
        audio=AudioPreparationSource(
            source_key=source_key,
            storage_prefix=_storage_prefix_for(job.id),
            source_version_id=source_version_id,
        ),
        storage=storage,
        processor=processor,
        vad=vad,
        normalization=AudioNormalizationOptions(sample_rate=16_000, channels=1),
        chunking=route.chunking,
        limits=limits,
    )

    return _build_recognition_targets(prepared)


__all__ = ["prepare_recognition_targets", "prepare_transcription"]
