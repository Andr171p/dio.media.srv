"""Построение capability-задач из манифеста и сборка результатов ``video_analysis``."""

import asyncio
from collections.abc import Mapping
from dataclasses import dataclass
from uuid import UUID

from ddf.application.storage import ObjectStorage, StoredObjectRef, read_bytes

from src.application.images.dtos import NormalizedImageSource
from src.application.inference import InferenceResultRef, StoredInferenceResponse
from src.application.inference.exceptions import InferenceCallConflictError, InferenceResultUnavailableError
from src.application.inference.recovery import InferenceEnvelopeStore
from src.application.ocr.dtos import OcrResult, OcrTask
from src.application.vision.commands import MAX_VISION_RESULT_BYTES
from src.application.vision.dtos import VisionResult, VisionTask, build_vision_task
from src.domain.assets import generated_asset_id
from src.domain.processing import ProcessingJob

from .dtos import PreparedFrame, PreparedVideoManifest, VideoAnalysisResult, VisualObservation
from .exceptions import PreparationConflictError
from .keys import timeline_result_key
from .targets import frame_target, validate_prepared_job, visual_step
from .types import VideoFailurePolicy

TIMELINE_ARTIFACT_TYPE = "timeline"
TIMELINE_FILENAME = "timeline.jsonl"
TIMELINE_CONTENT_TYPE = "application/x-ndjson"

MAX_TIMELINE_BYTES = 64 * 1024 * 1024


@dataclass(frozen=True, slots=True)
class AssembledVideoArtifacts:
    result: VideoAnalysisResult
    has_timeline: bool
    has_transcript: bool


@dataclass(slots=True)
class _CollectedTimeline:
    lines: list[str]
    ocr_completed: int = 0
    vision_completed: int = 0
    visual_failed: int = 0


def _frame_source(frame: PreparedFrame, *, max_bytes: int) -> NormalizedImageSource:
    return NormalizedImageSource(
        ref=StoredObjectRef(key=frame.object_key, size_bytes=frame.size_bytes, sha256=frame.sha256),
        width=frame.width,
        height=frame.height,
        max_bytes=max_bytes,
    )


def build_visual_tasks(
    job: ProcessingJob,
    manifest: PreparedVideoManifest,
    *,
    source_key: str,
    source_version_id: str | None,
    max_frame_bytes: int,
) -> tuple[tuple[OcrTask, ...], tuple[VisionTask, ...]]:
    """Формирует списки самодостаточных ``OcrTask`` и ``VisionTask`` по зафиксированному манифесту."""

    spec, execution = validate_prepared_job(job, manifest, source_key=source_key, source_version_id=source_version_id)

    ocr_tasks: list[OcrTask] = []
    vision_tasks: list[VisionTask] = []

    for frame in manifest.frames:
        source = _frame_source(frame, max_bytes=max_frame_bytes)

        if spec.ocr is not None and execution.ocr is not None:
            ocr_tasks.append(
                OcrTask(
                    target=frame_target(job, frame, "ocr", execution.ocr.model),
                    source=source,
                    languages=spec.ocr.languages,
                )
            )

        if spec.vision is not None and execution.vision is not None:
            vision_tasks.append(
                build_vision_task(
                    target=frame_target(job, frame, "vision", execution.vision.model),
                    source=source,
                    spec=spec.vision,
                    execution=execution.vision,
                )
            )

    return tuple(ocr_tasks), tuple(vision_tasks)


async def _read_frame_result[R: (OcrResult, VisionResult)](
    store: InferenceEnvelopeStore[R],
    job: ProcessingJob,
    frame: PreparedFrame,
    ref: InferenceResultRef,
) -> R:
    if (stored := await store.read(ref.object_key, call_id=ref.call_id)) is None:
        raise InferenceResultUnavailableError(ref.call_id)

    if stored.call_id != ref.call_id or stored.job_id != job.id or stored.source_key != frame.object_key:
        raise InferenceCallConflictError(ref.call_id, "video_frame_result")

    return stored.result


async def _read_optional_frame_result[R: (OcrResult, VisionResult)](
    store: InferenceEnvelopeStore[R],
    job: ProcessingJob,
    frame: PreparedFrame,
    ref: InferenceResultRef | None,
) -> tuple[R | None, bool]:
    """Возвращает (результат, completed). Если ref is None — (None, False)."""

    if ref is None:
        return None, False

    result = await _read_frame_result(store, job, frame, ref)
    return result, True


async def _collect_frame_results(
    job: ProcessingJob,
    frame: PreparedFrame,
    *,
    ocr_enabled: bool,
    vision_enabled: bool,
    ocr_store: InferenceEnvelopeStore[OcrResult],
    vision_store: InferenceEnvelopeStore[VisionResult],
    ocr_ref: InferenceResultRef | None,
    vision_ref: InferenceResultRef | None,
) -> tuple[OcrResult | None, VisionResult | None, int, int, int]:
    ocr_result: OcrResult | None = None
    vision_result: VisionResult | None = None
    ocr_ok = vision_ok = False
    failed = 0

    async with asyncio.TaskGroup() as tg:
        ocr_task = tg.create_task(_read_optional_frame_result(ocr_store, job, frame, ocr_ref)) if ocr_enabled else None
        vision_task = (
            tg.create_task(_read_optional_frame_result(vision_store, job, frame, vision_ref))
            if vision_enabled
            else None
        )

    if ocr_task is not None:
        ocr_result, ocr_ok = ocr_task.result()
        if not ocr_ok:
            failed += 1

    if vision_task is not None:
        vision_result, vision_ok = vision_task.result()
        if not vision_ok:
            failed += 1

    return ocr_result, vision_result, int(ocr_ok), int(vision_ok), failed


async def _collect_timeline_lines(
    job: ProcessingJob,
    manifest: PreparedVideoManifest,
    *,
    ocr_enabled: bool,
    vision_enabled: bool,
    ocr_refs: Mapping[str, InferenceResultRef | None],
    vision_refs: Mapping[str, InferenceResultRef | None],
    storage: ObjectStorage,
) -> tuple[list[str], int, int, int]:
    ocr_store = InferenceEnvelopeStore[OcrResult](storage, envelope_type=StoredInferenceResponse[OcrResult])
    vision_store = InferenceEnvelopeStore[VisionResult](
        storage,
        envelope_type=StoredInferenceResponse[VisionResult],
        max_bytes=MAX_VISION_RESULT_BYTES,
    )

    collected = _CollectedTimeline(lines=[])

    for frame in manifest.frames:
        ocr_ref = ocr_refs.get(visual_step(frame.index, "ocr")) if ocr_enabled else None
        vision_ref = vision_refs.get(visual_step(frame.index, "vision")) if vision_enabled else None

        ocr_result, vision_result, ocr_ok, vision_ok, failed = await _collect_frame_results(
            job,
            frame,
            ocr_enabled=ocr_enabled,
            vision_enabled=vision_enabled,
            ocr_store=ocr_store,
            vision_store=vision_store,
            ocr_ref=ocr_ref,
            vision_ref=vision_ref,
        )

        collected.ocr_completed += ocr_ok
        collected.vision_completed += vision_ok
        collected.visual_failed += failed

        observation = VisualObservation(
            frame_index=frame.index,
            timestamp_ms=frame.timestamp_ms,
            reason=frame.reason,
            ocr=ocr_result,
            vision=vision_result,
        )
        collected.lines.append(observation.model_dump_json())

    return (
        collected.lines,
        collected.ocr_completed,
        collected.vision_completed,
        collected.visual_failed,
    )


async def _persist_timeline(job_id: UUID, lines: list[str], *, storage: ObjectStorage) -> None:
    payload = ("\n".join(lines) + "\n").encode("utf-8")
    if len(payload) > MAX_TIMELINE_BYTES:
        raise PreparationConflictError("Assembled video timeline exceeds maximum artifact size")

    key = timeline_result_key(job_id)
    if not await storage.upload_if_absent(payload, key, TIMELINE_CONTENT_TYPE):
        existing = await read_bytes(storage, key, max_bytes=MAX_TIMELINE_BYTES)
        if existing != payload:
            raise PreparationConflictError("Conflicting assembled video timeline")


async def assemble_video_analysis(
    job: ProcessingJob,
    manifest: PreparedVideoManifest,
    *,
    source_key: str,
    source_version_id: str | None,
    ocr_refs: Mapping[str, InferenceResultRef | None],
    vision_refs: Mapping[str, InferenceResultRef | None],
    transcript_ready: bool,
    audio_failed_count: int,
    storage: ObjectStorage,
) -> AssembledVideoArtifacts:
    """Читает checkpoints кадров, формирует ``timeline.jsonl`` и итоговый ``VideoAnalysisResult``."""

    spec, _ = validate_prepared_job(job, manifest, source_key=source_key, source_version_id=source_version_id)
    strict = spec.failure_policy == VideoFailurePolicy.STRICT

    lines, ocr_completed, vision_completed, visual_failed = await _collect_timeline_lines(
        job,
        manifest,
        ocr_enabled=spec.ocr is not None,
        vision_enabled=spec.vision is not None,
        ocr_refs=ocr_refs,
        vision_refs=vision_refs,
        storage=storage,
    )

    failed_count = visual_failed + audio_failed_count
    if strict and (failed_count > 0 or bool(manifest.gaps)):
        raise PreparationConflictError("Strict video analysis cannot publish partial results")

    has_timeline = bool(lines)
    if has_timeline:
        await _persist_timeline(job.id, lines, storage=storage)

    if not has_timeline and not transcript_ready:
        raise PreparationConflictError("Video analysis produced no publishable artifacts")

    partial = failed_count > 0 or bool(manifest.gaps)
    summary = VideoAnalysisResult(
        duration_ms=manifest.duration_ms,
        processed_range=manifest.processed_range,
        candidates_count=manifest.candidates_count,
        selected_frames_count=len(manifest.frames),
        ocr_completed_count=ocr_completed,
        vision_completed_count=vision_completed,
        failed_inferences_count=failed_count,
        transcript_asset_id=generated_asset_id(job.id, "transcript") if transcript_ready else None,
        timeline_asset_id=generated_asset_id(job.id, TIMELINE_ARTIFACT_TYPE) if has_timeline else None,
        partial=partial,
        selection_budget_exhausted=manifest.selection_budget_exhausted,
    )
    return AssembledVideoArtifacts(result=summary, has_timeline=has_timeline, has_transcript=transcript_ready)


__all__ = [
    "TIMELINE_ARTIFACT_TYPE",
    "TIMELINE_CONTENT_TYPE",
    "TIMELINE_FILENAME",
    "AssembledVideoArtifacts",
    "assemble_video_analysis",
    "build_visual_tasks",
]
