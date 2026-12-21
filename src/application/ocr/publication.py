"""Публикация результата OCR поверх общего ``processing.publication``."""

from uuid import UUID

from ddf.application.storage import ObjectStorage, read_bytes

from src.application.inference import InferenceCall, StoredInferenceResponse
from src.application.inference.calls import InferenceStatus
from src.application.inference.exceptions import InferenceCallConflictError, InferenceResultUnavailableError
from src.application.inference.recovery import InferenceEnvelopeStore
from src.application.processing.publication import (
    PublicationScope,
    PublicationTransaction,
    publish_job_result,
    read_staged_artifact_bytes,
    stage_job_artifact,
)
from src.domain.assets import AssetRef
from src.domain.processing import ProcessingJob

from .dtos import OcrResult

OCR_CONTENT_TYPE = "application/json"
OCR_FILENAME = "ocr.json"
OCR_ARTIFACT_TYPE = "ocr"

MAX_OCR_RESULT_BYTES = 64 * 1024 * 1024


async def finalize_ocr_summary(job: ProcessingJob, call: InferenceCall, *, storage: ObjectStorage) -> OcrResult:
    """Копирует ``OcrResult`` из inference checkpoint в ``processing/{job}/result/ocr.json`` и возвращает его."""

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

    return result


async def finalize_ocr_result(job: ProcessingJob, call: InferenceCall, *, storage: ObjectStorage) -> str:
    await finalize_ocr_summary(job, call, storage=storage)
    return f"processing/{job.id}/result/{OCR_FILENAME}"


async def stage_ocr(job_id: UUID, *, storage: ObjectStorage, storage_id: str, scope: PublicationScope) -> UUID:
    source_key = f"processing/{job_id}/result/{OCR_FILENAME}"
    OcrResult.model_validate_json(await read_bytes(storage, source_key, max_bytes=MAX_OCR_RESULT_BYTES))
    return await stage_job_artifact(
        job_id,
        artifact_type=OCR_ARTIFACT_TYPE,
        filename=OCR_FILENAME,
        content_type=OCR_CONTENT_TYPE,
        storage=storage,
        storage_id=storage_id,
        scope=scope,
        max_bytes=MAX_OCR_RESULT_BYTES,
    )


async def publish_ocr(job_id: UUID, asset_id: UUID, *, storage: ObjectStorage, scope: PublicationScope) -> None:
    data = await read_staged_artifact_bytes(
        job_id,
        asset_id,
        artifact_type=OCR_ARTIFACT_TYPE,
        storage=storage,
        scope=scope,
        max_bytes=MAX_OCR_RESULT_BYTES,
    )
    if data is None:
        return

    result = OcrResult.model_validate_json(data)
    await publish_job_result(
        job_id,
        result=result,
        artifacts=(AssetRef(id=asset_id, type=OCR_ARTIFACT_TYPE),),
        scope=scope,
    )


__all__ = [
    "OCR_ARTIFACT_TYPE",
    "OCR_CONTENT_TYPE",
    "OCR_FILENAME",
    "PublicationScope",
    "PublicationTransaction",
    "finalize_ocr_result",
    "finalize_ocr_summary",
    "publish_ocr",
    "stage_ocr",
]
