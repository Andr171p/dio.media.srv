"""Video analysis multimodal processing workflow."""

import asyncio
from datetime import timedelta
from uuid import UUID

from temporalio import workflow

with workflow.unsafe.imports_passed_through():
    from src.infra.temporal.contracts import AssembleVideoInput, FinalizedJobOutput, VideoExecutionPlan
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

    from .capabilities import execute_batched_capability, execute_transcription_branch
    from .processing import run_processing_lifecycle, stage_and_publish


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

            is_local_ocr = plan.ocr_provider == "rapidocr"
            ocr_queue = OCR_LOCAL_TASK_QUEUE if is_local_ocr else OCR_CLOUD_TASK_QUEUE
            ocr_retry = OCR_LOCAL_RETRY_POLICY if is_local_ocr else DEFAULT_RETRY_POLICY

            ocr_coro = execute_batched_capability(
                plan.ocr_tasks,
                activity_name=ActivityName.EXECUTE_OCR_BATCH,
                task_queue=ocr_queue,
                batch_size=16,
                max_attempts=1 if is_local_ocr else 3,
                best_effort=plan.best_effort,
                retry_policy=ocr_retry,
            )
            vision_coro = execute_batched_capability(
                plan.vision_tasks,
                activity_name=ActivityName.EXECUTE_VISION_BATCH,
                task_queue=VISION_TASK_QUEUE,
                batch_size=16,
                max_attempts=3,
                best_effort=plan.best_effort,
                retry_policy=VISION_RETRY_POLICY,
            )
            audio_coro = execute_transcription_branch(plan.audio_plan, best_effort=plan.best_effort)

            ocr_outcomes, vision_outcomes, audio_outcome = await asyncio.gather(ocr_coro, vision_coro, audio_coro)

            finalized = await workflow.execute_activity(
                ActivityName.ASSEMBLE_VIDEO_RESULTS,
                AssembleVideoInput(
                    job_id=job_id,
                    ocr_outcomes=ocr_outcomes,
                    vision_outcomes=vision_outcomes,
                    audio_outcome=audio_outcome,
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
