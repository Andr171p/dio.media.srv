"""Общие операции lifecycle, построения задач и публикации ``ProcessingJob``."""

from uuid import UUID

from ddf.application.storage import StoredObjectRef
from sqlalchemy.ext.asyncio import AsyncSession
from temporalio import activity
from temporalio.exceptions import ApplicationError

from src.application.images.dtos import RawImageSource
from src.application.inference.commands import abandon_unfinished_inference_calls
from src.application.ocr.commands import OCR_INFERENCE_STEP
from src.application.ocr.dtos import OcrExecution, OcrSpec
from src.application.ocr.operations import OCR_OPERATION
from src.application.ocr.publication import finalize_ocr_summary
from src.application.processing import commands
from src.application.processing.exceptions import ProcessingNotRunningError
from src.application.processing.publication import publish_job_result, stage_job_artifact
from src.application.transcription.dtos import TranscriptionSpec
from src.application.transcription.publication import (
    TRANSCRIPT_ARTIFACT_TYPE,
    TRANSCRIPT_CONTENT_TYPE,
    TRANSCRIPT_FILENAME,
    read_transcription_summary,
)
from src.application.transcription.routing import TranscriptionRoute
from src.application.video_analysis.assembly import (
    TIMELINE_ARTIFACT_TYPE,
    TIMELINE_CONTENT_TYPE,
    TIMELINE_FILENAME,
    assemble_video_analysis,
)
from src.application.video_analysis.manifest import load_prepared_video
from src.application.video_analysis.operations import VIDEO_ANALYSIS_OPERATION
from src.application.vision.commands import VISION_INFERENCE_STEP
from src.application.vision.dtos import VisionExecution, VisionSpec
from src.application.vision.operations import VISION_OPERATION
from src.application.vision.publication import finalize_vision_summary
from src.domain.assets import PRIMARY_STORAGE_ID, AssetRef
from src.domain.processing import JsonObject, ProcessingJob, ProcessingStatus
from src.infra.providers.aitunnel import AITUNNEL_PROVIDER
from src.infra.temporal.activities.utils import heartbeat_every
from src.infra.temporal.contracts import (
    ArtifactStageSpec,
    AssembleVideoInput,
    BatchImageItem,
    CompleteProcessingInput,
    FinalizedJobOutput,
    FinalizeInferenceInput,
    OcrBatch,
    StageArtifactInput,
    TranscriptionPlan,
    VisionBatch,
)
from src.infra.temporal.dependencies.inference import inference_repository, log_inference_usage
from src.infra.temporal.dependencies.processing import get_processing_deps, publication_scope, session_factory
from src.infra.temporal.names import ActivityName

from ._helpers import load_call, load_job, load_source_blob
from ._progress import safe_report_job_progress


@activity.defn(name=ActivityName.START_PROCESSING)
async def start_processing(job_id: UUID) -> ProcessingStatus:
    deps = get_processing_deps()

    async with session_factory() as session:
        job = await commands.start_processing_job(
            job_id,
            asset_repository=deps.asset_repository(session),
            job_repository=deps.job_repository(session),
            outbox=deps.outbox(session),
            uow=session,
        )
        if job.status == ProcessingStatus.RUNNING:
            await safe_report_job_progress(
                job.id,
                reporter=deps.progress,
                session_factory=session_factory,
                phase="preparing",
                force=True,
            )
        return job.status


async def _abandon_unfinished_calls(job: ProcessingJob, session: AsyncSession) -> None:
    """Workflow вызывает FAIL/CONFIRM_CANCELLATION после остановки всех inference activities задачи."""

    if job.status in {ProcessingStatus.FAILED, ProcessingStatus.CANCELLED}:
        await abandon_unfinished_inference_calls(
            job.id,
            repository=inference_repository(session),
            publish_usage=log_inference_usage,
            uow=session,
        )


@activity.defn(name=ActivityName.FAIL_PROCESSING)
async def fail_processing(job_id: UUID, failure_code: str) -> ProcessingStatus:
    deps = get_processing_deps()

    async with session_factory() as session:
        job = await commands.fail_processing_job(
            job_id,
            failure_code=failure_code,
            job_repository=deps.job_repository(session),
            outbox=deps.outbox(session),
            uow=session,
        )
        await _abandon_unfinished_calls(job, session)
        return job.status


@activity.defn(name=ActivityName.REQUEST_PROCESSING_CANCELLATION)
async def request_processing_cancellation(job_id: UUID) -> ProcessingStatus:
    deps = get_processing_deps()

    async with session_factory() as session:
        job = await commands.cancel_processing_job(
            job_id,
            job_repository=deps.job_repository(session),
            outbox=deps.outbox(session),
            uow=session,
        )
        return job.status


@activity.defn(name=ActivityName.CONFIRM_PROCESSING_CANCELLATION)
async def confirm_processing_cancellation(job_id: UUID) -> ProcessingStatus:
    deps = get_processing_deps()

    async with session_factory() as session:
        job = await commands.confirm_processing_cancellation(
            job_id,
            job_repository=deps.job_repository(session),
            outbox=deps.outbox(session),
            uow=session,
        )
        await _abandon_unfinished_calls(job, session)
        return job.status


@activity.defn(name=ActivityName.STAGE_ARTIFACT)
async def stage_artifact(request: StageArtifactInput) -> UUID:
    deps = get_processing_deps()
    await safe_report_job_progress(
        request.job_id,
        reporter=deps.progress,
        session_factory=session_factory,
        phase="assembling",
        force=True,
    )

    async with heartbeat_every():
        return await stage_job_artifact(
            request.job_id,
            artifact_type=request.spec.artifact_type,
            filename=request.spec.filename,
            content_type=request.spec.content_type,
            storage=deps.storage,
            storage_id=PRIMARY_STORAGE_ID,
            scope=publication_scope,
        )


@activity.defn(name=ActivityName.COMPLETE_PROCESSING)
async def complete_processing(request: CompleteProcessingInput) -> None:
    artifacts = tuple(AssetRef(id=item.asset_id, type=item.artifact_type) for item in request.artifacts)

    async with heartbeat_every():
        await publish_job_result(
            request.job_id,
            result=request.result,
            artifacts=artifacts,
            scope=publication_scope,
        )


@activity.defn(name=ActivityName.BUILD_OCR_TASK)
async def build_ocr_task(job_id: UUID) -> OcrBatch:
    deps = get_processing_deps()
    job = await load_job(job_id, deps=deps, session_factory=session_factory, expected_operation=OCR_OPERATION)
    if job.status != ProcessingStatus.RUNNING:
        raise ProcessingNotRunningError(job.id)

    blob = await load_source_blob(job, deps=deps, session_factory=session_factory)
    spec = OcrSpec.model_validate(job.spec)
    execution = OcrExecution.model_validate(job.execution)

    return OcrBatch(
        job_id=job.id,
        execution=execution,
        languages=spec.languages,
        items=(
            BatchImageItem(
                step=OCR_INFERENCE_STEP,
                source=RawImageSource(
                    ref=StoredObjectRef(key=blob.key, version_id=blob.version_id),
                    max_bytes=deps.config.max_source_size_bytes,
                ),
            ),
        ),
    )


@activity.defn(name=ActivityName.FINALIZE_OCR)
async def finalize_ocr(request: FinalizeInferenceInput) -> JsonObject:
    deps = get_processing_deps()

    async with heartbeat_every():
        job = await load_job(
            request.job_id,
            deps=deps,
            session_factory=session_factory,
            expected_operation=OCR_OPERATION,
        )
        call = await load_call(request.result_ref.call_id, session_factory=session_factory)
        summary = await finalize_ocr_summary(job, call, storage=deps.storage)
        return summary.model_dump(mode="json")


@activity.defn(name=ActivityName.BUILD_VISION_TASK)
async def build_vision_task_activity(job_id: UUID) -> VisionBatch:
    deps = get_processing_deps()
    job = await load_job(job_id, deps=deps, session_factory=session_factory, expected_operation=VISION_OPERATION)
    if job.status != ProcessingStatus.RUNNING:
        raise ProcessingNotRunningError(job.id)

    blob = await load_source_blob(job, deps=deps, session_factory=session_factory)
    spec = VisionSpec.model_validate(job.spec)
    execution = VisionExecution.model_validate(job.execution)

    if execution.model.provider != AITUNNEL_PROVIDER:
        raise ApplicationError(
            f"Vision provider unavailable: {execution.model.provider}",
            type="VisionProviderUnavailable",
            non_retryable=True,
        )

    return VisionBatch(
        job_id=job.id,
        execution=execution,
        language=spec.language,
        items=(
            BatchImageItem(
                step=VISION_INFERENCE_STEP,
                source=RawImageSource(
                    ref=StoredObjectRef(key=blob.key, version_id=blob.version_id),
                    max_bytes=deps.config.max_source_size_bytes,
                ),
            ),
        ),
    )


@activity.defn(name=ActivityName.FINALIZE_VISION)
async def finalize_vision(request: FinalizeInferenceInput) -> JsonObject:
    deps = get_processing_deps()

    async with heartbeat_every():
        job = await load_job(
            request.job_id,
            deps=deps,
            session_factory=session_factory,
            expected_operation=VISION_OPERATION,
        )
        call = await load_call(request.result_ref.call_id, session_factory=session_factory)
        summary = await finalize_vision_summary(job, call, storage=deps.storage)
        return summary.model_dump(mode="json")


@activity.defn(name=ActivityName.BUILD_TRANSCRIPTION_PLAN)
async def build_transcription_plan(job_id: UUID) -> TranscriptionPlan:
    deps = get_processing_deps()
    job = await load_job(job_id, deps=deps, session_factory=session_factory, expected_operation="transcribe")
    if job.status != ProcessingStatus.RUNNING:
        raise ProcessingNotRunningError(job.id)

    blob = await load_source_blob(job, deps=deps, session_factory=session_factory)
    spec = TranscriptionSpec.model_validate(job.spec)
    route = TranscriptionRoute.model_validate(job.execution)

    return TranscriptionPlan(
        job_id=job.id,
        source_key=blob.key,
        source_version_id=blob.version_id,
        spec=spec,
        route=route,
        output_key=f"processing/{job.id}/result/{TRANSCRIPT_FILENAME}",
        step_prefix="transcribe",
        namespace="audio",
        offset_ms=0,
        recognition_concurrency=deps.recognition_concurrency,
    )


@activity.defn(name=ActivityName.FINALIZE_TRANSCRIPTION)
async def finalize_transcription(job_id: UUID) -> JsonObject:
    deps = get_processing_deps()

    async with heartbeat_every():
        await load_job(job_id, deps=deps, session_factory=session_factory, expected_operation="transcribe")
        summary = await read_transcription_summary(job_id, storage=deps.storage)
        return summary.model_dump(mode="json")


@activity.defn(name=ActivityName.ASSEMBLE_VIDEO_RESULTS)
async def assemble_video_results(request: AssembleVideoInput) -> FinalizedJobOutput:
    deps = get_processing_deps()

    async with heartbeat_every():
        job = await load_job(
            request.job_id,
            deps=deps,
            session_factory=session_factory,
            expected_operation=VIDEO_ANALYSIS_OPERATION,
        )
        if job.status != ProcessingStatus.RUNNING:
            raise ProcessingNotRunningError(job.id)

        await safe_report_job_progress(
            job.id,
            reporter=deps.progress,
            session_factory=session_factory,
            phase="assembling",
            force=True,
        )

        blob = await load_source_blob(job, deps=deps, session_factory=session_factory)
        manifest = await load_prepared_video(
            job,
            source_key=blob.key,
            source_version_id=blob.version_id,
            storage=deps.storage,
            max_bytes=deps.video_config.max_manifest_bytes,
        )

        ocr_refs = {step: outcome.result_ref(job.id) for step, outcome in request.ocr_outcomes.items()}
        vision_refs = {step: outcome.result_ref(job.id) for step, outcome in request.vision_outcomes.items()}

        assembled = await assemble_video_analysis(
            job,
            manifest,
            source_key=blob.key,
            source_version_id=blob.version_id,
            ocr_refs=ocr_refs,
            vision_refs=vision_refs,
            transcript_ready=request.audio_outcome.transcript_ready,
            audio_failed_count=request.audio_outcome.failed_count,
            storage=deps.storage,
        )

        artifacts: list[ArtifactStageSpec] = []
        if assembled.has_transcript:
            artifacts.append(
                ArtifactStageSpec(
                    artifact_type=TRANSCRIPT_ARTIFACT_TYPE,
                    filename=TRANSCRIPT_FILENAME,
                    content_type=TRANSCRIPT_CONTENT_TYPE,
                )
            )
        if assembled.has_timeline:
            artifacts.append(
                ArtifactStageSpec(
                    artifact_type=TIMELINE_ARTIFACT_TYPE,
                    filename=TIMELINE_FILENAME,
                    content_type=TIMELINE_CONTENT_TYPE,
                )
            )

        return FinalizedJobOutput(summary=assembled.result.model_dump(mode="json"), artifacts=tuple(artifacts))
