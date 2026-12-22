"""Video analysis multimodal processing workflow."""

import asyncio
from datetime import timedelta
from uuid import UUID

from temporalio import workflow

with workflow.unsafe.imports_passed_through():
    from src.application.video_analysis.targets import VisualCapability, visual_step
    from src.infra.temporal.contracts import (
        AssembleVideoInput,
        BatchImageItem,
        FinalizedJobOutput,
        PlannedFrame,
        TaskOutcome,
        VideoExecutionPlan,
    )
    from src.infra.temporal.names import ActivityName, WorkflowName
    from src.infra.temporal.policies import (
        DEFAULT_RETRY_POLICY,
        OCR_LOCAL_RETRY_POLICY,
        STORAGE_RETRY,
        VISION_RETRY_POLICY,
    )
    from src.infra.temporal.queues import (
        OCR_CLOUD_TASK_QUEUE,
        OCR_LOCAL_TASK_QUEUE,
        PROCESSING_TASK_QUEUE,
        VIDEO_TASK_QUEUE,
        VISION_TASK_QUEUE,
    )

    from .capabilities import (
        execute_batched_capability,
        execute_transcription_branch,
        gather_or_cancel,
        image_batches,
    )
    from .processing import run_processing_lifecycle, stage_and_publish


def _frame_items(frames: tuple[PlannedFrame, ...], capability: VisualCapability) -> tuple[BatchImageItem, ...]:
    return tuple(BatchImageItem(step=visual_step(frame.index, capability), source=frame.source) for frame in frames)


async def _execute_ocr(plan: VideoExecutionPlan) -> dict[str, TaskOutcome]:
    if plan.ocr is None:
        return {}

    is_local = plan.ocr.execution.model.provider == "rapidocr"
    return await execute_batched_capability(
        _frame_items(plan.frames, "ocr"),
        adapter=image_batches(plan.ocr),
        activity_name=ActivityName.EXECUTE_OCR_BATCH,
        task_queue=OCR_LOCAL_TASK_QUEUE if is_local else OCR_CLOUD_TASK_QUEUE,
        batch_size=16,
        max_attempts=1 if is_local else 3,
        best_effort=plan.best_effort,
        retry_policy=OCR_LOCAL_RETRY_POLICY if is_local else DEFAULT_RETRY_POLICY,
    )


async def _execute_vision(plan: VideoExecutionPlan) -> dict[str, TaskOutcome]:
    if plan.vision is None:
        return {}

    return await execute_batched_capability(
        _frame_items(plan.frames, "vision"),
        adapter=image_batches(plan.vision),
        activity_name=ActivityName.EXECUTE_VISION_BATCH,
        task_queue=VISION_TASK_QUEUE,
        batch_size=16,
        max_attempts=3,
        best_effort=plan.best_effort,
        retry_policy=VISION_RETRY_POLICY,
    )


@workflow.defn(name=WorkflowName.VIDEO_ANALYSIS)
class VideoAnalysisWorkflow:
    @workflow.run
    async def run(self, job_id: UUID) -> None:
        async def _body() -> None:
            plan = await workflow.execute_activity(
                ActivityName.PREPARE_VIDEO_PLAN,
                job_id,
                result_type=VideoExecutionPlan,
                task_queue=VIDEO_TASK_QUEUE,
                start_to_close_timeout=timedelta(minutes=30),
                schedule_to_close_timeout=timedelta(hours=2),
                heartbeat_timeout=timedelta(seconds=30),
                cancellation_type=workflow.ActivityCancellationType.WAIT_CANCELLATION_COMPLETED,
                retry_policy=STORAGE_RETRY,
            )

            ocr = asyncio.ensure_future(_execute_ocr(plan))
            vision = asyncio.ensure_future(_execute_vision(plan))
            audio = asyncio.ensure_future(execute_transcription_branch(plan.audio_plan, best_effort=plan.best_effort))
            await gather_or_cancel(ocr, vision, audio)

            finalized = await workflow.execute_activity(
                ActivityName.ASSEMBLE_VIDEO_RESULTS,
                AssembleVideoInput(
                    job_id=job_id,
                    ocr_outcomes=ocr.result(),
                    vision_outcomes=vision.result(),
                    audio_outcome=audio.result(),
                ),
                result_type=FinalizedJobOutput,
                task_queue=PROCESSING_TASK_QUEUE,
                start_to_close_timeout=timedelta(minutes=5),
                schedule_to_close_timeout=timedelta(minutes=15),
                heartbeat_timeout=timedelta(seconds=30),
                cancellation_type=workflow.ActivityCancellationType.WAIT_CANCELLATION_COMPLETED,
                retry_policy=STORAGE_RETRY,
            )
            await stage_and_publish(job_id, result=finalized.summary, artifacts=finalized.artifacts)

        await run_processing_lifecycle(job_id, _body, default_error_code="video_analysis_failed")
