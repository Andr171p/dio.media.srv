from typing import Protocol

import logging
from collections.abc import Mapping
from uuid import UUID, uuid4

from ddf.application.storage import ObjectStorage, VersionedStorage

from src.application.audio import (
    AudioNormalizationOptions,
    AudioPreparationLimits,
    AudioPreparationSource,
    AudioProcessor,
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

logger = logging.getLogger(__name__)


class PrepareAudioStorage(ObjectStorage, VersionedStorage, Protocol):
    """Хранилище с upload и листингом версий: изоляция по ``run_id`` и GC соседних prefix."""


def _audio_root_for(job_id: UUID, namespace: str = "audio") -> str:
    return f"processing/{job_id}/{namespace}/"


def _storage_prefix_for(job_id: UUID, run_id: UUID, namespace: str = "audio") -> str:
    """Prefix одного вызова prepare: изолирует zombie-writer'ов; соседи чистятся после успеха."""
    return f"{_audio_root_for(job_id, namespace)}{run_id}/"


async def _delete_other_audio_run_prefixes(
    storage: VersionedStorage,
    job_id: UUID,
    *,
    keep: UUID,
    namespace: str = "audio",
    batch_size: int = 100,
    max_rounds: int = 50,
) -> None:
    """Удаляет все версии под ``processing/{job_id}/{namespace}/``, кроме текущего ``keep`` run."""

    if batch_size <= 0 or max_rounds <= 0:
        raise ValueError("Cleanup limits must be positive.")

    root = _audio_root_for(job_id, namespace)
    keep_prefix = f"{root}{keep}/"

    for _ in range(max_rounds):
        stale: list[tuple[str, str]] = []

        async for obj in storage.list_object_versions(prefix=root):
            if obj.key.startswith(keep_prefix):
                continue

            stale.append((obj.key, obj.version_id))

            if len(stale) >= batch_size:
                break

        if not stale:
            return

        for key, version_id in stale:
            await storage.delete(storage_key=key, version_id=version_id)

    raise RuntimeError(f"Audio prepare prefix cleanup did not converge for job {job_id}.")


def plan_transcription(
    spec: TranscriptionSpec,
    *,
    config: TranscriptionConfig,
    recognizers: Mapping[str, AnySpeechRecognizer],
) -> TranscriptionRoute:
    """Формирует зафиксированный маршрут транскрибации и проверяет возможности модели."""

    route = resolve_transcription_route(spec, config)

    if (recognizer := recognizers.get(route.model.provider)) is None:
        raise TranscriptionProviderUnavailableError(route.model.provider)

    recognizer.validate(build_recognition_spec(spec, route), model=route.model.id)
    return route


def prepare_transcription(
    _asset: Asset,
    spec: TranscriptionSpec,
    *,
    config: TranscriptionConfig,
    recognizers: Mapping[str, AnySpeechRecognizer],
) -> JsonObject:
    return plan_transcription(spec, config=config, recognizers=recognizers).model_dump(mode="json")


async def prepare_audio_targets(
    job_id: UUID,
    *,
    route: TranscriptionRoute,
    source_key: str,
    processor: AudioProcessor,
    vad: VoiceActivityDetector,
    storage: PrepareAudioStorage,
    limits: AudioPreparationLimits,
    source_version_id: str | None = None,
    namespace: str = "audio",
) -> PreparedRecognition:
    """Переиспользуемая capability-подготовка аудио-чанков (не зависит от ProcessingJob)."""

    run_id = uuid4()

    prepared = await prepare_audio(
        audio=AudioPreparationSource(
            source_key=source_key,
            storage_prefix=_storage_prefix_for(job_id, run_id, namespace),
            source_version_id=source_version_id,
        ),
        storage=storage,
        processor=processor,
        vad=vad,
        normalization=AudioNormalizationOptions(sample_rate=16_000, channels=1),
        chunking=route.chunking,
        limits=limits,
    )

    # noinspection TooBroadException
    try:
        await _delete_other_audio_run_prefixes(storage, job_id, keep=run_id, namespace=namespace)
    except Exception:
        logger.exception("Sibling audio prefix GC failed for job %s (run_id=%s)", job_id, run_id)

    return PreparedRecognition(
        mode=route.mode,
        duration_ms=prepared.info.duration_ms,
        targets=tuple(
            RecognitionTarget(
                object_key=prepared.chunk_key(chunk.index),
                chunk=chunk,
            )
            for chunk in prepared.chunks
        ),
    )


async def prepare_recognition_targets(
    job: ProcessingJob,
    *,
    source_key: str,
    processor: AudioProcessor,
    vad: VoiceActivityDetector,
    storage: PrepareAudioStorage,
    limits: AudioPreparationLimits,
    source_version_id: str | None = None,
) -> PreparedRecognition:
    """Подготавливает аудио и возвращает ссылки на чанки для standalone TranscriptionJob."""

    if job.status != ProcessingStatus.RUNNING:
        raise ProcessingNotRunningError(job.id)

    route = TranscriptionRoute.model_validate(job.execution)
    return await prepare_audio_targets(
        job.id,
        route=route,
        source_key=source_key,
        source_version_id=source_version_id,
        processor=processor,
        vad=vad,
        storage=storage,
        limits=limits,
    )


__all__ = ["plan_transcription", "prepare_audio_targets", "prepare_recognition_targets", "prepare_transcription"]
