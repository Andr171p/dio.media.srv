"""Выполнение inference для video analysis."""

from ddf.application.storage import ObjectStorage, StoredObjectRef

from src.application.imaging.preparation import ImagePreparer
from src.application.inference import InferenceResultRef, InferenceScope
from src.application.ocr.commands import recognize_image_target
from src.application.ocr.recognizer import OcrRecognizer
from src.application.vision.analyzer import ImageAnalyzer
from src.application.vision.commands import ImagePreparer as VisionImagePreparer
from src.application.vision.commands import analyze_image_target
from src.domain.processing import ProcessingJob

from .dtos import PreparedFrame, PreparedVideoManifest
from .exceptions import PreparationConflictError
from .targets import frame_target, resolve_frame, validate_prepared_job


def _stored_object_ref(frame: PreparedFrame) -> StoredObjectRef:
    return StoredObjectRef(key=frame.object_key, size_bytes=frame.size_bytes, sha256=frame.sha256)


async def recognize_frame(
    job: ProcessingJob,
    manifest: PreparedVideoManifest,
    frame_index: int,
    *,
    source_key: str,
    source_version_id: str | None,
    recognizer: OcrRecognizer,
    preparer: ImagePreparer,
    storage: ObjectStorage,
    scope: InferenceScope,
    max_source_bytes: int,
) -> InferenceResultRef:
    spec, execution = validate_prepared_job(job, manifest, source_key=source_key, source_version_id=source_version_id)

    if spec.ocr is None or execution.ocr is None:
        raise PreparationConflictError("OCR is not enabled for this job")

    frame = resolve_frame(manifest, frame_index)
    target = frame_target(job, frame, "ocr", execution.ocr.model)

    return await recognize_image_target(
        job,
        target,
        spec=spec.ocr,
        ref=_stored_object_ref(frame),
        recognizer=recognizer,
        preparer=preparer,
        storage=storage,
        scope=scope,
        max_source_bytes=max_source_bytes,
    )


async def analyze_frame(
    job: ProcessingJob,
    manifest: PreparedVideoManifest,
    frame_index: int,
    *,
    source_key: str,
    source_version_id: str | None,
    analyzer: ImageAnalyzer,
    preparer: VisionImagePreparer,
    storage: ObjectStorage,
    scope: InferenceScope,
    max_source_bytes: int,
) -> InferenceResultRef:
    spec, execution = validate_prepared_job(job, manifest, source_key=source_key, source_version_id=source_version_id)

    if spec.vision is None or execution.vision is None:
        raise PreparationConflictError("Vision is not enabled for this job")

    frame = resolve_frame(manifest, frame_index)
    target = frame_target(job, frame, "vision", execution.vision.model)

    return await analyze_image_target(
        job, target,
        spec=spec.vision,
        execution=execution.vision,
        ref=_stored_object_ref(frame),
        analyzer=analyzer,
        preparer=preparer,
        storage=storage,
        scope=scope,
        max_source_bytes=max_source_bytes,
    )


__all__ = ["analyze_frame", "recognize_frame"]
