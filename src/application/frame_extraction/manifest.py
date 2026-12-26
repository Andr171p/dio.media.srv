"""Валидация, чтение и восстановление checkpoint извлечения кадров."""

from ddf.application.exceptions import NotFoundError
from ddf.application.storage import ObjectStorage, read_bytes
from pydantic import ValidationError

from src.domain.assets import generated_asset_id
from src.domain.processing import ProcessingJob

from .consts import EXTRACTION_VERSION, FRAME_EXTRACTION_OPERATION
from .dtos import ExtractFramesExecution, ExtractFramesManifest, ExtractFramesResult, ExtractFramesSpec
from .exceptions import ExtractionConflictError, ExtractionUnavailableError
from .keys import extraction_manifest_key, frame_artifact_type, frame_filename, frame_result_key


def validate_execution(execution: ExtractFramesExecution) -> None:
    if execution.extraction_version != EXTRACTION_VERSION:
        raise ExtractionConflictError("Unsupported extraction version")

    if execution.selection != "hold_last":
        raise ExtractionConflictError("Unexpected frame selection policy")

    if execution.jpeg_subsample != "444":
        raise ExtractionConflictError("Unexpected JPEG subsample")


def validate_manifest(
    manifest: ExtractFramesManifest,
    job: ProcessingJob,
    spec: ExtractFramesSpec,
    execution: ExtractFramesExecution,
    *,
    source_key: str,
    source_version_id: str | None,
) -> None:
    expected = {
        "job_id": job.id,
        "source_key": source_key,
        "source_version_id": source_version_id,
        "fingerprint": job.fingerprint,
        "extraction_version": execution.extraction_version,
    }

    if any(getattr(manifest, k) != v for k, v in expected.items()):
        raise ExtractionConflictError("Extraction identity mismatch")

    if spec.video_stream_index is not None and manifest.video_stream_index != spec.video_stream_index:
        raise ExtractionConflictError("Video stream mismatch")

    requested = tuple(record.frame.requested_ms for record in manifest.frames)

    if requested != spec.timestamps_ms:
        raise ExtractionConflictError("Extracted timestamps mismatch")

    for record in manifest.frames:
        artifact_type = frame_artifact_type(record.frame.requested_ms)
        filename = frame_filename(record.frame.requested_ms, spec.format)

        if (
            record.frame.artifact.type != artifact_type
            or record.frame.artifact.id != generated_asset_id(job.id, artifact_type)
            or record.object_key != frame_result_key(job.id, filename)
        ):
            raise ExtractionConflictError("Extracted frame identity mismatch")


def result_from_manifest(manifest: ExtractFramesManifest) -> ExtractFramesResult:
    return ExtractFramesResult(
        duration_ms=manifest.duration_ms,
        frames=tuple(record.frame for record in manifest.frames),
    )


async def read_manifest(storage: ObjectStorage, key: str, *, max_bytes: int) -> ExtractFramesManifest | None:
    try:
        content = await read_bytes(storage, key, max_bytes=max_bytes)
    except NotFoundError:
        return None

    try:
        return ExtractFramesManifest.model_validate_json(content)
    except ValidationError:
        raise ExtractionConflictError("Invalid published extraction manifest") from None


async def load_extracted_frames(
    job: ProcessingJob,
    *,
    source_key: str,
    source_version_id: str | None,
    storage: ObjectStorage,
    max_bytes: int = 1 * 1024**2,
) -> ExtractFramesManifest:
    if job.operation != FRAME_EXTRACTION_OPERATION:
        raise ExtractionConflictError("Unexpected processing operation")

    spec = ExtractFramesSpec.model_validate(job.spec)
    execution = ExtractFramesExecution.model_validate(job.execution)
    validate_execution(execution)

    if (manifest := await read_manifest(storage, extraction_manifest_key(job.id), max_bytes=max_bytes)) is None:
        raise ExtractionUnavailableError("Extraction manifest is unavailable")

    validate_manifest(manifest, job, spec, execution, source_key=source_key, source_version_id=source_version_id)
    return manifest
