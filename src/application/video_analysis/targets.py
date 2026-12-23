"""Детерминированные логические шаги inference."""

from typing import Literal

from src.application.inference import InferenceTarget, ModelRef
from src.domain.processing import ProcessingJob

from .dtos import PreparedFrame, PreparedVideoManifest, VideoAnalysisExecution, VideoAnalysisSpec
from .exceptions import PreparationConflictError
from .manifest import validate_execution, validate_manifest

type VisualCapability = Literal["ocr", "vision"]


def visual_step(frame_index: int, capability: VisualCapability) -> str:
    if frame_index < 0:
        raise ValueError("Invalid frame index")

    return f"video:{frame_index:08d}:{capability}"


def audio_step(chunk_index: int) -> str:
    if chunk_index < 0:
        raise ValueError("Invalid audio chunk index")

    return f"video:audio:{chunk_index:06d}:transcribe"


def frame_target(
    job: ProcessingJob,
    frame: PreparedFrame,
    capability: VisualCapability,
    model: ModelRef,
) -> InferenceTarget:
    return InferenceTarget(
        job_id=job.id,
        step=visual_step(frame.index, capability),
        model=model,
        source_key=frame.object_key,
        attempt=1,
    )


def resolve_frame(manifest: PreparedVideoManifest, index: int) -> PreparedFrame:
    if not 0 <= index < len(manifest.frames):
        raise PreparationConflictError("Invalid prepared frame index")

    frame = manifest.frames[index]

    if frame.index != index:
        raise PreparationConflictError("Prepared frame ordering mismatch")

    return frame


def validate_prepared_job(
    job: ProcessingJob,
    manifest: PreparedVideoManifest,
    *,
    source_key: str,
    source_version_id: str | None,
) -> tuple[VideoAnalysisSpec, VideoAnalysisExecution]:
    if job.operation != "video_analysis":
        raise PreparationConflictError("Unexpected processing operation")

    spec = VideoAnalysisSpec.model_validate(job.spec)
    execution = VideoAnalysisExecution.model_validate(job.execution)

    validate_execution(spec, execution)
    validate_manifest(manifest, job, spec, execution, source_key=source_key, source_version_id=source_version_id)

    return spec, execution
