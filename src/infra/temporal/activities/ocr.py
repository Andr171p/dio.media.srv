"""OCR Temporal activities: recognize -> finalize -> stage -> publish."""

from functools import partial
from uuid import UUID

from temporalio import activity
from temporalio.exceptions import ApplicationError

from src.application.ocr import commands, publication
from src.application.ocr.dtos import OcrExecution
from src.application.ocr.recognizer import OcrRecognizer
from src.application.processing.workspace import purge_processing_workspace
from src.domain.assets import PRIMARY_STORAGE_ID
from src.infra.temporal.activities.utils import heartbeat_every
from src.infra.temporal.dependencies.ocr import (
    get_ocr_deps,
    image_preparer,
    inference_scope,
    publication_scope,
    session_factory,
    storage,
)
from src.infra.temporal.errors import handle_provider_errors
from src.infra.temporal.names import ActivityName

from ._helpers import load_call, load_job, load_source_blob

_load_job = partial(
    load_job,
    get_deps=get_ocr_deps,
    session_factory=session_factory,
    expected_operation="ocr",
)

_load_source = partial(load_source_blob, get_deps=get_ocr_deps, session_factory=session_factory)

_load_call = partial(load_call, session_factory=session_factory)


def _resolve_recognizer(provider: str) -> OcrRecognizer:
    deps = get_ocr_deps()

    if (recognizer := deps.recognizers.get(provider)) is None:
        raise ApplicationError(
            f"OCR provider unavailable: {provider}",
            type="OcrProviderUnavailable",
            non_retryable=True,
        )

    return recognizer


@activity.defn(name=ActivityName.RESOLVE_OCR_PROVIDER)
async def resolve_ocr_provider(job_id: UUID) -> str:
    """Возвращает provider из зафиксированного ``OcrExecution`` для маршрутизации очереди."""

    job = await _load_job(job_id)
    execution = OcrExecution.model_validate(job.execution)
    return execution.model.provider


@activity.defn(name=ActivityName.RECOGNIZE_IMAGE)
async def recognize_image(job_id: UUID, attempt: int = 1) -> UUID:
    deps = get_ocr_deps()

    async with heartbeat_every():
        job = await _load_job(job_id)
        blob = await _load_source(job)

        execution = OcrExecution.model_validate(job.execution)

        recognizer = _resolve_recognizer(execution.model.provider)

        with handle_provider_errors():
            result = await commands.recognize_image(
                job,
                source_key=blob.key,
                source_version_id=blob.version_id,
                recognizer=recognizer,
                preparer=image_preparer,
                storage=storage,
                scope=inference_scope,
                max_source_bytes=deps.processing.config.max_source_size_bytes,
                attempt=attempt,
            )

        return result.call_id


@activity.defn(name=ActivityName.FINALIZE_OCR)
async def finalize_ocr(job_id: UUID, call_id: UUID) -> str:
    """Переносит ``OcrResult`` из inference checkpoint в стабильный result key."""

    async with heartbeat_every():
        job = await _load_job(job_id)
        call = await _load_call(call_id)

        if call.job_id != job.id:
            raise ApplicationError(
                "Inference call belongs to another job",
                type="InferenceCallMismatch",
                non_retryable=True,
            )

        return await publication.finalize_ocr_result(job, call, storage=storage)


@activity.defn(name=ActivityName.STAGE_OCR)
async def stage_ocr(job_id: UUID) -> UUID:
    """Результат — ID generated ``Asset`` в ``QUARANTINED`` или уже ``READY`` при повторе."""

    async with heartbeat_every():
        return await publication.stage_ocr(
            job_id,
            storage=storage,
            storage_id=PRIMARY_STORAGE_ID,
            scope=publication_scope,
        )


@activity.defn(name=ActivityName.PUBLISH_OCR)
async def publish_ocr(job_id: UUID, asset_id: UUID) -> None:
    async with heartbeat_every():
        await publication.publish_ocr(job_id, asset_id, storage=storage, scope=publication_scope)


@activity.defn(name=ActivityName.PURGE_PROCESSING_WORKSPACE)
async def purge_processing_workspace_activity(job_id: UUID) -> None:
    async with heartbeat_every():
        await purge_processing_workspace(job_id, storage=storage, multipart_storage=storage)
