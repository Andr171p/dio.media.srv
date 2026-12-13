from collections.abc import Callable
from contextlib import AbstractAsyncContextManager
from dataclasses import dataclass
from uuid import UUID

from ddf.application.outbox import OutboxStore
from ddf.application.storage import ObjectStorage, read_bytes
from ddf.application.uow import UnitOfWork
from ddf.application.utils import get_or_raise_not_found

from src.application.assets import AssetRepository
from src.application.assets.commands import create_generated_asset
from src.application.assets.exceptions import GeneratedAssetConflictError, GeneratedAssetUnavailableError
from src.application.inference import InferenceCall, InferenceStatus, StoredInferenceResponse
from src.application.inference.exceptions import InferenceCallConflictError, InferenceResultUnavailableError
from src.application.inference.keys import build_inference_result_key
from src.application.inference.recovery import InferenceEnvelopeStore
from src.application.processing import ProcessingJobRepository
from src.application.processing.commands import complete_processing_job
from src.application.processing.exceptions import ProcessingNotRunningError
from src.domain.assets import Asset, AssetOrigin, AssetRef, BlobRef, FileMeta, generated_asset_id
from src.domain.processing import ProcessingJob, ProcessingStatus

from .commands import MAX_VISION_RESULT_BYTES, VISION_INFERENCE_STEP
from .dtos import VisionExecution, VisionResult, VisionSummary

VISION_CONTENT_TYPE = "application/json"
VISION_FILENAME = "vision.json"
VISION_ARTIFACT_TYPE = "vision"


@dataclass(frozen=True, slots=True)
class PublicationTransaction:
    asset_repository: AssetRepository
    job_repository: ProcessingJobRepository
    outbox: OutboxStore
    uow: UnitOfWork


type PublicationScope = Callable[[], AbstractAsyncContextManager[PublicationTransaction]]


def _result_key(job_id: UUID) -> str:
    return f"processing/{job_id}/result/{VISION_FILENAME}"


def _checkpoint_key(job: ProcessingJob, call: InferenceCall) -> str:
    if call.job_id != job.id:
        raise InferenceCallConflictError(call.id, "job_id")

    if call.step != VISION_INFERENCE_STEP:
        raise InferenceCallConflictError(call.id, "step")

    if call.attempt != 1:
        raise InferenceCallConflictError(call.id, "attempt")

    model = VisionExecution.model_validate(job.execution).model
    if call.provider != model.provider or call.model != model.id:
        raise InferenceCallConflictError(call.id, "model")

    if call.status != InferenceStatus.SUCCEEDED or call.result_key is None:
        raise InferenceResultUnavailableError(call.id)

    if call.result_key != build_inference_result_key(job.id, call.id):
        raise InferenceCallConflictError(call.id, "result_key")

    return call.result_key


async def finalize_vision_result(job: ProcessingJob, call: InferenceCall, *, storage: ObjectStorage) -> None:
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


async def _materialize_vision(job_id: UUID, *, storage: ObjectStorage, storage_id: str) -> tuple[BlobRef, FileMeta]:
    asset_id = generated_asset_id(job_id, VISION_ARTIFACT_TYPE)
    target_key = f"assets/{asset_id}/{VISION_FILENAME}"
    data = await read_bytes(storage, _result_key(job_id), max_bytes=MAX_VISION_RESULT_BYTES)
    VisionResult.model_validate_json(data)

    created = await storage.upload_if_absent(data, target_key, VISION_CONTENT_TYPE)
    object_meta = await storage.get_metadata(target_key)
    if object_meta.size != len(data) or object_meta.content_type != VISION_CONTENT_TYPE:
        raise GeneratedAssetConflictError(asset_id)

    if not created:
        existing = await read_bytes(
            storage,
            target_key,
            version_id=object_meta.version_id,
            max_bytes=MAX_VISION_RESULT_BYTES,
        )
        if existing != data:
            raise GeneratedAssetConflictError(asset_id)

    return (
        BlobRef(storage_id=storage_id, key=target_key, version_id=object_meta.version_id),
        FileMeta(filename=VISION_FILENAME, content_type=VISION_CONTENT_TYPE, size_bytes=len(data)),
    )


async def stage_vision(
    job: ProcessingJob,
    *,
    storage: ObjectStorage,
    storage_id: str,
    scope: PublicationScope,
) -> UUID:
    if job.status != ProcessingStatus.RUNNING:
        raise ProcessingNotRunningError(job.id)

    blob, meta = await _materialize_vision(job.id, storage=storage, storage_id=storage_id)

    async with scope() as tx:
        asset = await create_generated_asset(
            job.id,
            VISION_ARTIFACT_TYPE,
            blob=blob,
            meta=meta,
            asset_repository=tx.asset_repository,
            job_repository=tx.job_repository,
            outbox=tx.outbox,
            uow=tx.uow,
        )

    return asset.id


async def publish_vision(
    job: ProcessingJob,
    asset_id: UUID,
    *,
    storage: ObjectStorage,
    scope: PublicationScope,
) -> None:
    if asset_id != generated_asset_id(job.id, VISION_ARTIFACT_TYPE):
        raise GeneratedAssetConflictError(asset_id)

    artifact = AssetRef(id=asset_id, type=VISION_ARTIFACT_TYPE)
    if job.status == ProcessingStatus.SUCCEEDED:
        if artifact not in job.artifacts:
            raise GeneratedAssetConflictError(asset_id)

        return

    if job.status != ProcessingStatus.RUNNING:
        raise ProcessingNotRunningError(job.id)

    async with scope() as tx:
        asset = await get_or_raise_not_found(tx.asset_repository.read, asset_id, Asset)

    if asset.origin != AssetOrigin.GENERATED or asset.generated_by_job_id != job.id or asset.scope != job.scope:
        raise GeneratedAssetConflictError(asset_id)

    if not asset.is_ready or asset.blob is None:
        raise GeneratedAssetUnavailableError(asset_id)

    blob = asset.blob
    data = await read_bytes(storage, blob.key, version_id=blob.version_id, max_bytes=MAX_VISION_RESULT_BYTES)
    result = VisionResult.model_validate_json(data)

    async with scope() as tx:
        await complete_processing_job(
            job.id,
            result=VisionSummary(kind=result.kind, description=result.description),
            artifacts=(artifact,),
            asset_repository=tx.asset_repository,
            job_repository=tx.job_repository,
            outbox=tx.outbox,
            uow=tx.uow,
        )
