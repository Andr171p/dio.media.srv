"""Публикация результата OCR: finalize -> stage generated asset -> complete job."""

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
from src.application.inference import InferenceCall, StoredInferenceResponse
from src.application.inference.calls import InferenceStatus
from src.application.inference.exceptions import InferenceCallConflictError, InferenceResultUnavailableError
from src.application.inference.recovery import InferenceEnvelopeStore
from src.application.processing import ProcessingJobRepository
from src.application.processing.commands import complete_processing_job
from src.application.processing.exceptions import ProcessingNotRunningError
from src.domain.assets import Asset, AssetOrigin, AssetRef, BlobRef, FileMeta, generated_asset_id
from src.domain.processing import ProcessingJob, ProcessingStatus

from .dtos import OcrResult

OCR_CONTENT_TYPE = "application/json"
OCR_FILENAME = "ocr.json"
OCR_ARTIFACT_TYPE = "ocr"

MAX_OCR_RESULT_BYTES = 64 * 1024 * 1024


@dataclass(frozen=True, slots=True)
class MaterializedOcr:
    blob: BlobRef
    meta: FileMeta


@dataclass(frozen=True, slots=True)
class PublicationTransaction:
    asset_repository: AssetRepository
    job_repository: ProcessingJobRepository
    outbox: OutboxStore
    uow: UnitOfWork


type PublicationScope = Callable[[], AbstractAsyncContextManager[PublicationTransaction]]


async def finalize_ocr_result(job: ProcessingJob, call: InferenceCall, *, storage: ObjectStorage) -> str:
    """Копирует ``OcrResult`` из inference checkpoint в ``processing/{job}/result/ocr.json``."""

    if call.job_id != job.id:
        raise InferenceCallConflictError(call.id, "job_id")

    if call.status != InferenceStatus.SUCCEEDED or call.result_key is None:
        raise InferenceResultUnavailableError(call.id)

    envelope_store = InferenceEnvelopeStore[OcrResult](
        storage,
        envelope_type=StoredInferenceResponse[OcrResult],
        max_bytes=MAX_OCR_RESULT_BYTES,
    )

    if (stored := await envelope_store.read(call.result_key, call_id=call.id)) is None:
        raise InferenceResultUnavailableError(call.id)

    if stored.call_id != call.id or stored.job_id != job.id:
        raise InferenceCallConflictError(call.id, "stored_response")

    result = stored.result
    object_key = f"processing/{job.id}/result/{OCR_FILENAME}"
    payload = result.model_dump_json().encode("utf-8")

    if not await storage.upload_if_absent(payload, object_key, OCR_CONTENT_TYPE):
        existing = OcrResult.model_validate_json(await read_bytes(storage, object_key, max_bytes=MAX_OCR_RESULT_BYTES))

        if existing != result:
            raise ValueError("Conflicting OCR result")

    return object_key


async def materialize_ocr(job_id: UUID, *, storage: ObjectStorage, storage_id: str) -> MaterializedOcr:
    asset_id = generated_asset_id(job_id, OCR_ARTIFACT_TYPE)

    source_key = f"processing/{job_id}/result/{OCR_FILENAME}"
    target_key = f"assets/{asset_id}/{OCR_FILENAME}"

    data = await read_bytes(storage, source_key, max_bytes=MAX_OCR_RESULT_BYTES)

    # Проверяем структуру до публикации Blob.
    OcrResult.model_validate_json(data)

    created = await storage.upload_if_absent(data, target_key, OCR_CONTENT_TYPE)
    object_meta = await storage.get_metadata(target_key)

    if not created:
        existing = await read_bytes(
            storage,
            target_key,
            version_id=object_meta.version_id,
            max_bytes=MAX_OCR_RESULT_BYTES,
        )

        if existing != data:
            raise GeneratedAssetConflictError(asset_id)

    if object_meta.size != len(data):
        raise GeneratedAssetConflictError(asset_id)

    return MaterializedOcr(
        blob=BlobRef(storage_id=storage_id, key=target_key, version_id=object_meta.version_id),
        meta=FileMeta(filename=OCR_FILENAME, content_type=OCR_CONTENT_TYPE, size_bytes=len(data)),
    )


async def stage_ocr(job_id: UUID, *, storage: ObjectStorage, storage_id: str, scope: PublicationScope) -> UUID:
    """Создаёт generated ``Asset`` и отправляет его в карантин перед публикацией."""

    async with scope() as tx:
        job = await get_or_raise_not_found(tx.job_repository.read, job_id, ProcessingJob)

        if job.status != ProcessingStatus.RUNNING:
            raise ProcessingNotRunningError(job.id)

    materialized = await materialize_ocr(job_id, storage=storage, storage_id=storage_id)

    async with scope() as tx:
        asset = await create_generated_asset(
            job_id,
            OCR_ARTIFACT_TYPE,
            blob=materialized.blob,
            meta=materialized.meta,
            asset_repository=tx.asset_repository,
            job_repository=tx.job_repository,
            outbox=tx.outbox,
            uow=tx.uow,
        )

        return asset.id


async def publish_ocr(job_id: UUID, asset_id: UUID, *, storage: ObjectStorage, scope: PublicationScope) -> None:
    expected_id = generated_asset_id(job_id, OCR_ARTIFACT_TYPE)

    if asset_id != expected_id:
        raise GeneratedAssetConflictError(asset_id)

    async with scope() as tx:
        job = await get_or_raise_not_found(tx.job_repository.read, job_id, ProcessingJob)

        artifact = AssetRef(id=asset_id, type=OCR_ARTIFACT_TYPE)

        if job.status == ProcessingStatus.SUCCEEDED:
            if artifact not in job.artifacts:
                raise GeneratedAssetConflictError(asset_id)

            return

        if job.status != ProcessingStatus.RUNNING:
            raise ProcessingNotRunningError(job.id)

        asset = await get_or_raise_not_found(tx.asset_repository.read, asset_id, Asset)

        if asset.origin != AssetOrigin.GENERATED or asset.generated_by_job_id != job.id or asset.scope != job.scope:
            raise GeneratedAssetConflictError(asset_id)

        if not asset.is_ready or asset.blob is None:
            raise GeneratedAssetUnavailableError(asset_id)

        blob = asset.blob

    data = await read_bytes(storage, blob.key, version_id=blob.version_id, max_bytes=MAX_OCR_RESULT_BYTES)
    result = OcrResult.model_validate_json(data)

    async with scope() as tx:
        await complete_processing_job(
            job_id,
            result=result,
            artifacts=(artifact,),
            asset_repository=tx.asset_repository,
            job_repository=tx.job_repository,
            outbox=tx.outbox,
            uow=tx.uow,
        )


__all__ = [
    "PublicationScope",
    "PublicationTransaction",
    "finalize_ocr_result",
    "publish_ocr",
    "stage_ocr",
]
