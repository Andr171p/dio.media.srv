"""Публикация результата Vision поверх общего ``processing.publication``."""

from uuid import UUID

from ddf.application.storage import ObjectStorage, read_bytes

from src.application.inference import InferenceCall, InferenceStatus, StoredInferenceResponse
from src.application.inference.exceptions import InferenceCallConflictError, InferenceResultUnavailableError
from src.application.inference.keys import build_inference_result_key
from src.application.inference.recovery import InferenceEnvelopeStore
from src.application.processing.exceptions import ProcessingNotRunningError
from src.application.processing.publication import (
    PublicationScope,
    PublicationTransaction,
    publish_job_result,
    read_staged_artifact_bytes,
    stage_job_artifact,
)
from src.domain.assets import AssetRef
from src.domain.processing import ProcessingJob, ProcessingStatus

from .commands import MAX_VISION_RESULT_BYTES, VISION_INFERENCE_STEP
from .dtos import VisionExecution, VisionResult, VisionSummary

VISION_CONTENT_TYPE = "application/json"
VISION_FILENAME = "vision.json"
VISION_ARTIFACT_TYPE = "vision"


def _result_key(job_id: UUID) -> str:
    return f"processing/{job_id}/result/{VISION_FILENAME}"


def _checkpoint_key(job: ProcessingJob, call: InferenceCall) -> str:
    if call.job_id != job.id:
        raise InferenceCallConflictError(call.id, "job_id")

    if call.step != VISION_INFERENCE_STEP:
        raise InferenceCallConflictError(call.id, "step")

    model = VisionExecution.model_validate(job.execution).model
    if call.provider != model.provider or call.model != model.id:
        raise InferenceCallConflictError(call.id, "model")

    if call.status != InferenceStatus.SUCCEEDED or call.result_key is None:
        raise InferenceResultUnavailableError(call.id)

    if call.result_key != build_inference_result_key(job.id, call.id):
        raise InferenceCallConflictError(call.id, "result_key")

    return call.result_key


async def finalize_vision_summary(job: ProcessingJob, call: InferenceCall, *, storage: ObjectStorage) -> VisionSummary:
    if job.status != ProcessingStatus.RUNNING:
        raise ProcessingNotRunningError(job.id)

    checkpoint_key = _checkpoint_key(job, call)
    envelope_store = InferenceEnvelopeStore[VisionResult](
        storage,
        envelope_type=StoredInferenceResponse[VisionResult],
        max_bytes=MAX_VISION_RESULT_BYTES,
    )
    if (stored := await envelope_store.read(checkpoint_key, call_id=call.id)) is None:
        raise InferenceResultUnavailableError(call.id)

    if stored.call_id != call.id or stored.job_id != job.id:
        raise InferenceCallConflictError(call.id, "stored_response")

    result = stored.result
    key = _result_key(job.id)
    if not await storage.upload_if_absent(result.model_dump_json().encode("utf-8"), key, VISION_CONTENT_TYPE):
        existing = VisionResult.model_validate_json(await read_bytes(storage, key, max_bytes=MAX_VISION_RESULT_BYTES))

        if existing != result:
            raise InferenceCallConflictError(call.id, "vision_result")

    return VisionSummary(kind=result.kind, description=result.description)


async def finalize_vision_result(job: ProcessingJob, call: InferenceCall, *, storage: ObjectStorage) -> None:
    await finalize_vision_summary(job, call, storage=storage)


async def stage_vision(
    job: ProcessingJob,
    *,
    storage: ObjectStorage,
    storage_id: str,
    scope: PublicationScope,
) -> UUID:
    if job.status != ProcessingStatus.RUNNING:
        raise ProcessingNotRunningError(job.id)

    VisionResult.model_validate_json(await read_bytes(storage, _result_key(job.id), max_bytes=MAX_VISION_RESULT_BYTES))
    return await stage_job_artifact(
        job.id,
        artifact_type=VISION_ARTIFACT_TYPE,
        filename=VISION_FILENAME,
        content_type=VISION_CONTENT_TYPE,
        storage=storage,
        storage_id=storage_id,
        scope=scope,
        max_bytes=MAX_VISION_RESULT_BYTES,
    )


async def publish_vision(
    job: ProcessingJob,
    asset_id: UUID,
    *,
    storage: ObjectStorage,
    scope: PublicationScope,
) -> None:
    data = await read_staged_artifact_bytes(
        job.id,
        asset_id,
        artifact_type=VISION_ARTIFACT_TYPE,
        storage=storage,
        scope=scope,
        max_bytes=MAX_VISION_RESULT_BYTES,
    )
    if data is None:
        return

    result = VisionResult.model_validate_json(data)
    await publish_job_result(
        job.id,
        result=VisionSummary(kind=result.kind, description=result.description),
        artifacts=(AssetRef(id=asset_id, type=VISION_ARTIFACT_TYPE),),
        scope=scope,
    )


__all__ = [
    "VISION_ARTIFACT_TYPE",
    "VISION_CONTENT_TYPE",
    "VISION_FILENAME",
    "PublicationScope",
    "PublicationTransaction",
    "finalize_vision_result",
    "finalize_vision_summary",
    "publish_vision",
    "stage_vision",
]
