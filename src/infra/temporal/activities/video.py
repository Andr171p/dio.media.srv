"""Video preparation Temporal activities (очередь ``media.video``)."""

from uuid import UUID

from temporalio import activity

from src.application.frame_extraction.commands import FrameExtractionTask, extract_frames
from src.application.frame_extraction.dtos import ExtractFramesSpec
from src.application.frame_extraction.keys import frame_content_type, frame_filename
from src.application.frame_extraction.operations import FRAME_EXTRACTION_OPERATION
from src.application.processing.exceptions import ProcessingNotRunningError
from src.application.video.decoder import FrameCandidate
from src.application.video.dtos import SamplingPolicy
from src.application.video.execution import run_video_preparation
from src.application.video.extraction import LocalExtractedFrames
from src.application.video.preparation import CandidatesSelector, LocalPreparedFrames
from src.application.video.sampling import FrameSelector
from src.application.video_analysis.assembly import frame_image_source
from src.application.video_analysis.dtos import PreparedVideoManifest, VideoAnalysisExecution, VideoAnalysisSpec
from src.application.video_analysis.keys import transcript_result_key
from src.application.video_analysis.operations import VIDEO_ANALYSIS_OPERATION
from src.application.video_analysis.preparation import FramePreparationTask, prepare_video
from src.application.video_analysis.types import VideoFailurePolicy
from src.domain.processing import ProcessingJob, ProcessingStatus
from src.infra.temporal.activities.utils import heartbeat_every
from src.infra.temporal.contracts import (
    ArtifactStageSpec,
    FinalizedJobOutput,
    OcrBatch,
    PlannedFrame,
    TranscriptionPlan,
    VideoExecutionPlan,
    VisionBatch,
)
from src.infra.temporal.dependencies.video import get_video_deps, session_factory
from src.infra.temporal.names import ActivityName
from src.infra.video.scd import pixel_mae

from ._helpers import load_job, load_source_blob
from ._progress import safe_report_job_progress


def _make_selector(policy: SamplingPolicy) -> CandidatesSelector:
    selector = FrameSelector(policy, pixel_mae)

    def _select(candidate: FrameCandidate, needs_coverage: bool) -> str | None:
        decision = selector.consider(
            candidate.timestamp_ms,
            candidate.signature,
            force_coverage=needs_coverage,
        )
        return decision.reason.value if decision.reason is not None else None

    return _select


@activity.defn(name=ActivityName.PREPARE_VIDEO_PLAN)
async def prepare_video_plan(job_id: UUID) -> VideoExecutionPlan:
    deps = get_video_deps()

    async with heartbeat_every():
        job = await load_job(
            job_id,
            deps=deps.processing,
            session_factory=session_factory,
            expected_operation=VIDEO_ANALYSIS_OPERATION,
        )
        if job.status != ProcessingStatus.RUNNING:
            raise ProcessingNotRunningError(job.id)

        await safe_report_job_progress(
            job.id,
            reporter=deps.processing.progress,
            session_factory=session_factory,
            phase="preparing",
            force=True,
        )

        blob = await load_source_blob(job, deps=deps.processing, session_factory=session_factory)

        async def _run_frames(work: FramePreparationTask) -> LocalPreparedFrames:
            return await run_video_preparation(work, executor=deps.executor, semaphore=deps.semaphore)

        manifest = await prepare_video(
            job,
            source_key=blob.key,
            source_version_id=blob.version_id,
            storage=deps.storage,
            prober=deps.prober,
            decoder=deps.decoder,
            audio_extractor=deps.audio_extractor,
            selector_factory=_make_selector,
            run_frames=_run_frames,
            config=deps.config,
        )

        return build_video_execution_plan(
            job,
            manifest,
            max_frame_bytes=deps.config.max_frames_bytes,
            recognition_concurrency=deps.processing.recognition_concurrency,
        )


def build_video_execution_plan(
    job: ProcessingJob,
    manifest: PreparedVideoManifest,
    *,
    max_frame_bytes: int,
    recognition_concurrency: int,
) -> VideoExecutionPlan:
    """Собирает компактный wire-план по уже провалидированному манифесту подготовки."""

    spec = VideoAnalysisSpec.model_validate(job.spec)
    execution = VideoAnalysisExecution.model_validate(job.execution)

    frames = tuple(
        PlannedFrame(index=frame.index, source=frame_image_source(frame, max_bytes=max_frame_bytes))
        for frame in manifest.frames
    )
    ocr = (
        OcrBatch(job_id=job.id, execution=execution.ocr, languages=spec.ocr.languages)
        if spec.ocr is not None and execution.ocr is not None
        else None
    )
    vision = (
        VisionBatch(job_id=job.id, execution=execution.vision, language=spec.vision.language)
        if spec.vision is not None and execution.vision is not None
        else None
    )

    audio_plan: TranscriptionPlan | None = None
    if manifest.audio_object_key is not None and spec.transcription is not None and execution.transcription is not None:
        audio_plan = TranscriptionPlan(
            job_id=job.id,
            source_key=manifest.audio_object_key,
            source_version_id=None,
            spec=spec.transcription,
            route=execution.transcription,
            output_key=transcript_result_key(job.id),
            step_prefix="video:audio",
            namespace="video-audio",
            offset_ms=manifest.audio_start_ms or 0,
            recognition_concurrency=recognition_concurrency,
        )

    return VideoExecutionPlan(
        job_id=job.id,
        frames=frames,
        ocr=ocr,
        vision=vision,
        audio_plan=audio_plan,
        best_effort=spec.failure_policy == VideoFailurePolicy.BEST_EFFORT,
    )


@activity.defn(name=ActivityName.EXTRACT_FRAMES)
async def extract_video_frames(job_id: UUID) -> FinalizedJobOutput:
    deps = get_video_deps()

    async with heartbeat_every():
        job = await load_job(
            job_id,
            deps=deps.processing,
            session_factory=session_factory,
            expected_operation=FRAME_EXTRACTION_OPERATION,
        )
        if job.status != ProcessingStatus.RUNNING:
            raise ProcessingNotRunningError(job.id)

        await safe_report_job_progress(
            job.id,
            reporter=deps.processing.progress,
            session_factory=session_factory,
            phase="extracting",
            force=True,
        )

        blob = await load_source_blob(job, deps=deps.processing, session_factory=session_factory)

        async def _run_frames(work: FrameExtractionTask) -> LocalExtractedFrames:
            return await run_video_preparation(work, executor=deps.executor, semaphore=deps.semaphore)

        result = await extract_frames(
            job,
            source_key=blob.key,
            source_version_id=blob.version_id,
            storage=deps.storage,
            prober=deps.prober,
            extractor=deps.frame_extractor,
            run_frames=_run_frames,
            config=deps.extraction_config,
        )
        spec = ExtractFramesSpec.model_validate(job.spec)
        artifacts = tuple(
            ArtifactStageSpec(
                artifact_type=frame.artifact.type,
                filename=frame_filename(frame.requested_ms, spec.format),
                content_type=frame_content_type(spec.format),
            )
            for frame in result.frames
        )
        return FinalizedJobOutput(summary=result.model_dump(mode="json"), artifacts=artifacts)
