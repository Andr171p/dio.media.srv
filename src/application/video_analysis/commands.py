"""Выполнение inference для video analysis."""

from ddf.application.storage import ObjectStorage, StoredObjectRef

from src.application.images.dtos import NormalizedImageSource
from src.application.images.preparation import ImagePreparer
from src.application.inference import InferenceResultRef, InferenceScope
from src.application.ocr.commands import execute_ocr
from src.application.ocr.dtos import OcrTask
from src.application.ocr.recognizer import OcrRecognizer
from src.application.processing.exceptions import ProcessingNotRunningError
from src.application.transcription.commands import execute_recognition
from src.application.transcription.dtos import RecognitionResultRef, RecognitionTarget
from src.application.transcription.recognizer import SpeechRecognizer
from src.application.transcription.routing import build_recognition_task
from src.application.vision.analyzer import ImageAnalyzer
from src.application.vision.commands import execute_vision
from src.application.vision.dtos import build_vision_task
from src.domain.processing import ProcessingJob, ProcessingStatus

from .dtos import PreparedFrame, PreparedVideoManifest
from .exceptions import PreparationConflictError
from .targets import audio_step, frame_target, resolve_frame, validate_prepared_job


def _frame_image_source(frame: PreparedFrame, *, max_bytes: int) -> NormalizedImageSource:
    return NormalizedImageSource(
        ref=StoredObjectRef(key=frame.object_key, size_bytes=frame.size_bytes, sha256=frame.sha256),
        width=frame.width,
        height=frame.height,
        max_bytes=max_bytes,
    )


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
    """Выполняет OCR для видео фрейма."""

    if job.status != ProcessingStatus.RUNNING:
        raise ProcessingNotRunningError(job.id)

    spec, execution = validate_prepared_job(job, manifest, source_key=source_key, source_version_id=source_version_id)

    if spec.ocr is None or execution.ocr is None:
        raise PreparationConflictError("OCR is not enabled for this job")

    frame = resolve_frame(manifest, frame_index)
    task = OcrTask(
        target=frame_target(job, frame, "ocr", execution.ocr.model),
        source=_frame_image_source(frame, max_bytes=max_source_bytes),
        languages=spec.ocr.languages,
    )
    return await execute_ocr(task, recognizer=recognizer, preparer=preparer, storage=storage, scope=scope)


async def analyze_frame(
    job: ProcessingJob,
    manifest: PreparedVideoManifest,
    frame_index: int,
    *,
    source_key: str,
    source_version_id: str | None,
    analyzer: ImageAnalyzer,
    preparer: ImagePreparer,
    storage: ObjectStorage,
    scope: InferenceScope,
    max_source_bytes: int,
) -> InferenceResultRef:
    """Анализирует видео фрейм."""

    if job.status != ProcessingStatus.RUNNING:
        raise ProcessingNotRunningError(job.id)

    spec, execution = validate_prepared_job(job, manifest, source_key=source_key, source_version_id=source_version_id)

    if spec.vision is None or execution.vision is None:
        raise PreparationConflictError("Vision is not enabled for this job")

    frame = resolve_frame(manifest, frame_index)
    task = build_vision_task(
        target=frame_target(job, frame, "vision", execution.vision.model),
        source=_frame_image_source(frame, max_bytes=max_source_bytes),
        spec=spec.vision,
        execution=execution.vision,
    )
    return await execute_vision(task, analyzer=analyzer, preparer=preparer, storage=storage, scope=scope)


async def recognize_video_audio_chunk(
    job: ProcessingJob,
    manifest: PreparedVideoManifest,
    chunk_target: RecognitionTarget,
    *,
    source_key: str,
    source_version_id: str | None,
    recognizer: SpeechRecognizer,
    storage: ObjectStorage,
    scope: InferenceScope,
    max_source_bytes: int | None = None,
) -> RecognitionResultRef:
    """Выполняет трансрибацию части аудио дорожки видео."""

    if job.status != ProcessingStatus.RUNNING:
        raise ProcessingNotRunningError(job.id)

    spec, execution = validate_prepared_job(job, manifest, source_key=source_key, source_version_id=source_version_id)
    if spec.transcription is None or execution.transcription is None:
        raise PreparationConflictError("Transcription is not enabled for this job")

    task = build_recognition_task(
        job_id=job.id,
        step=audio_step(chunk_target.chunk.index),
        chunk_target=chunk_target,
        spec=spec.transcription,
        route=execution.transcription,
        max_source_bytes=max_source_bytes,
    )
    return await execute_recognition(task, recognizer=recognizer, storage=storage, scope=scope)
