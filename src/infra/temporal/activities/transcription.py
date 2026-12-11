"""Специфичные для транскрибации операции."""

import time
from uuid import UUID

from ddf.application.utils import get_or_raise_not_found
from temporalio import activity
from temporalio.exceptions import ApplicationError

from src.application.inference import InferenceCall
from src.application.processing.exceptions import ProcessingSourceUnavailableError
from src.application.processing.workspace import purge_processing_workspace
from src.application.transcription import commands, preparation, publication
from src.application.transcription.dtos import PreparedRecognition, RecognitionResultRef, RecognitionTarget
from src.application.transcription.exceptions import TranscriptionProviderUnavailableError
from src.application.transcription.recognizer import AsyncSpeechRecognizer, SpeechRecognizer
from src.application.transcription.routing import TranscriptionRoute
from src.application.transcription.types import RecognitionMode
from src.domain.assets import PRIMARY_STORAGE_ID, Asset, BlobRef
from src.domain.processing import ProcessingJob
from src.infra.observability import media_metrics
from src.infra.temporal.activities.utils import heartbeat_every
from src.infra.temporal.dependencies.transcription import (
    async_recognizers,
    audio_processor,
    direct_recognizers,
    get_transcription_deps,
    inference_scope,
    publication_scope,
    session_factory,
    storage,
)
from src.infra.temporal.errors import handle_provider_errors
from src.infra.temporal.names import ActivityName


async def _load_job(job_id: UUID) -> ProcessingJob:
    deps = get_transcription_deps()

    async with session_factory() as session:
        job = await get_or_raise_not_found(deps.processing.job_repository(session).read, job_id, ProcessingJob)

    if job.operation != "transcribe":
        raise ApplicationError("Unexpected processing operation", type="InvalidProcessingOperation", non_retryable=True)

    return job


async def _load_source(job: ProcessingJob) -> BlobRef:
    deps = get_transcription_deps()

    async with session_factory() as session:
        asset = await get_or_raise_not_found(deps.processing.asset_repository(session).read, job.asset_id, Asset)

    if not asset.is_ready or asset.scope != job.scope or asset.blob is None:
        raise ProcessingSourceUnavailableError(asset.id)

    if asset.blob.storage_id != PRIMARY_STORAGE_ID:
        raise ApplicationError("Unsupported source storage", type="UnsupportedStorage", non_retryable=True)

    return asset.blob


async def _load_call(call_id: UUID) -> InferenceCall:
    deps = get_transcription_deps()

    async with session_factory() as session:
        return await get_or_raise_not_found(deps.inference_repository(session).get, call_id, InferenceCall)


def _direct_recognizer(provider: str) -> SpeechRecognizer:
    if (recognizer := direct_recognizers.get(provider)) is None:
        raise TranscriptionProviderUnavailableError(provider)

    return recognizer


def _async_recognizer(provider: str) -> AsyncSpeechRecognizer:
    if (recognizer := async_recognizers.get(provider)) is None:
        raise TranscriptionProviderUnavailableError(provider)

    return recognizer


@activity.defn(name=ActivityName.PURGE_PROCESSING_WORKSPACE)
async def purge_processing_workspace_activity(job_id: UUID) -> None:
    """Best-effort cleanup of ephemeral ``processing/{job_id}/`` scratch."""

    async with heartbeat_every():
        started = time.perf_counter()
        try:
            await purge_processing_workspace(job_id, storage=storage, multipart_storage=storage)
        except Exception:
            media_metrics.workspace_purge(
                outcome="error",
                duration_ms=(time.perf_counter() - started) * 1000.0,
            )
            raise
        media_metrics.workspace_purge(
            outcome="ok",
            duration_ms=(time.perf_counter() - started) * 1000.0,
        )


@activity.defn(name=ActivityName.PREPARE_RECOGNITION_TARGETS)
async def prepare_recognition_targets(job_id: UUID) -> PreparedRecognition:
    deps = get_transcription_deps()

    async with heartbeat_every():
        job = await _load_job(job_id)
        blob = await _load_source(job)

        started = time.perf_counter()
        prepared = await preparation.prepare_recognition_targets(
            job,
            source_key=blob.key,
            source_version_id=blob.version_id,
            processor=audio_processor,
            vad=deps.vad,
            storage=storage,
            limits=deps.limits,
        )
        media_metrics.prepare_duration(
            (time.perf_counter() - started) * 1000.0,
            chunks=len(prepared.targets),
        )
        return prepared


@activity.defn(name=ActivityName.RECOGNIZE_AUDIO)
async def recognize_audio(job_id: UUID, target: RecognitionTarget) -> RecognitionResultRef:
    async with heartbeat_every():
        job = await _load_job(job_id)

        route = TranscriptionRoute.model_validate(job.execution)

        if route.mode != RecognitionMode.DIRECT:
            raise ApplicationError("Expected direct recognition", type="InvalidRecognitionMode", non_retryable=True)

        recognizer = _direct_recognizer(route.model.provider)

        started = time.perf_counter()
        with handle_provider_errors():
            result = await commands.recognize_audio(
                job,
                target,
                recognizer=recognizer,
                storage=storage,
                scope=inference_scope,
            )
        media_metrics.recognize_duration(
            (time.perf_counter() - started) * 1000.0,
            provider=route.model.provider,
            mode=route.mode.value,
        )
        return result


@activity.defn(name=ActivityName.SUBMIT_RECOGNITION)
async def submit_recognition(job_id: UUID, target: RecognitionTarget) -> UUID:
    async with heartbeat_every():
        job = await _load_job(job_id)

        route = TranscriptionRoute.model_validate(job.execution)

        if route.mode != RecognitionMode.ASYNC:
            raise ApplicationError(
                "Expected asynchronous recognition",
                type="InvalidRecognitionMode",
                non_retryable=True,
            )

        recognizer = _async_recognizer(route.model.provider)

        with handle_provider_errors():
            return await commands.submit_recognition(
                job,
                target,
                recognizer=recognizer,
                storage=storage,
                scope=inference_scope,
            )


@activity.defn(name=ActivityName.CHECK_RECOGNITION)
async def check_recognition(call_id: UUID) -> bool:
    """Короткая HTTP операция проверки результата операции с собственным timeout.

    На уровне workflow для неё можно установить ``start_to_close_timeout`` около 30 секунд
    и не задавать ``heartbeat_timeout``.
    """

    call = await _load_call(call_id)

    recognizer = _async_recognizer(call.provider)

    with handle_provider_errors(read_only=True):
        return await commands.check_recognition(call_id, recognizer=recognizer, scope=inference_scope)


@activity.defn(name=ActivityName.COLLECT_RECOGNITION)
async def collect_recognition(job_id: UUID, call_id: UUID, target: RecognitionTarget) -> RecognitionResultRef:
    """Может вызываться повторно без повторной отправки аудио провайдеру.

    Если результат уже сохранён в S3, application-команда должна использовать recovery envelope
    и завершить ``InferenceCall`` без дополнительного обращения к провайдеру.

    Небольшое повторное чтение ``InferenceCall`` здесь допустимо: activity использует его
    для dependency resolution, а application-команда - для собственных проверок и выполнения переходов.
    """

    async with heartbeat_every():
        job = await _load_job(job_id)
        call = await _load_call(call_id)

        if call.job_id != job.id:
            raise ApplicationError(
                "Inference call belongs to another job",
                type="InferenceCallMismatch",
                non_retryable=True,
            )

        recognizer = _async_recognizer(call.provider)

        with handle_provider_errors(read_only=True):
            return await commands.collect_recognition(
                job,
                call_id,
                target,
                recognizer=recognizer,
                storage=storage,
                scope=inference_scope,
            )


@activity.defn(name=ActivityName.MERGE_TRANSCRIPTS)
async def merge_transcripts(job_id: UUID, prepared: PreparedRecognition, results: list[RecognitionResultRef]) -> str:
    """Activity возвращает только ключ временного JSON-объекта.

    Полная транскрипция, включая тысячи сегментов и word timestamps, не попадает в Temporal History.
    """

    async with heartbeat_every():
        job = await _load_job(job_id)
        return await commands.merge_transcripts(job, prepared, results, storage=storage)


@activity.defn(name=ActivityName.STAGE_TRANSCRIPT)
async def stage_transcript(job_id: UUID) -> UUID:
    """Результат - ID generated ``Asset``,
    находящегося в ``QUARANTINED`` либо уже ``READY`` при повторном выполнении activity.
    """

    async with heartbeat_every():
        return await publication.stage_transcript(
            job_id,
            storage=storage,
            storage_id=PRIMARY_STORAGE_ID,
            scope=publication_scope,
        )


@activity.defn(name=ActivityName.PUBLISH_TRANSCRIPT)
async def publish_transcript(job_id: UUID, asset_id: UUID) -> None:
    async with heartbeat_every():
        await publication.publish_transcript(job_id, asset_id, storage=storage, scope=publication_scope)
