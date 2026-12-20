import asyncio
from uuid import UUID

from temporalio import workflow

with workflow.unsafe.imports_passed_through():
    from src.infra.temporal.names import ActivityName, WorkflowName
    from src.infra.temporal.policies import DEFAULT_RETRY_POLICY, STORAGE_RETRY
    from src.infra.temporal.queues import (
        OCR_CLOUD_TASK_QUEUE,
        OCR_LOCAL_TASK_QUEUE,
        PROCESSING_TASK_QUEUE,
        TRANSCRIPTION_TASK_QUEUE,
        VIDEO_TASK_QUEUE,
        VISION_TASK_QUEUE,
    )

    from .capabilities import execute_batched_capability
    from .processing import run_processing_lifecycle, stage_and_publish


@workflow.defn(name=WorkflowName.VIDEO_ANALYSIS)
class VideoAnalysisWorkflow:
    @workflow.run
    async def run(self, job_id: UUID) -> None:
        async def _body() -> None:
            # Тяжёлая декодирующая подготовка выполняется на выделенном пуле ``media.video``.
            plan = await workflow.execute_activity(
                ActivityName.PREPARE_VIDEO_PLAN,
                job_id,
                task_queue=VIDEO_TASK_QUEUE,
                retry_policy=STORAGE_RETRY,
            )

            ocr_queue = OCR_LOCAL_TASK_QUEUE if plan.ocr_provider == "rapidocr" else OCR_CLOUD_TASK_QUEUE

            ocr_coro = execute_batched_capability(
                plan.ocr_tasks,
                activity_name=ActivityName.EXECUTE_OCR_BATCH,
                task_queue=ocr_queue,
                batch_size=16,
                best_effort=plan.best_effort,
                retry_policy=DEFAULT_RETRY_POLICY,
            )
            vision_coro = execute_batched_capability(
                plan.vision_tasks,
                activity_name=ActivityName.EXECUTE_VISION_BATCH,
                task_queue=VISION_TASK_QUEUE,
                batch_size=16,
                best_effort=plan.best_effort,
                retry_policy=DEFAULT_RETRY_POLICY,
            )
            audio_coro = _run_video_transcription_branch(job_id, plan)

            ocr_outcomes, vision_outcomes, audio_outcome = await asyncio.gather(ocr_coro, vision_coro, audio_coro)

            finalized = await workflow.execute_activity(
                ActivityName.ASSEMBLE_VIDEO_RESULTS,
                args=[job_id, ocr_outcomes, vision_outcomes, audio_outcome],
                task_queue=PROCESSING_TASK_QUEUE,
                retry_policy=STORAGE_RETRY,
            )
            await stage_and_publish(job_id, result=finalized.summary, artifacts=finalized.artifacts)

        await run_processing_lifecycle(job_id, _body, default_error_code="video_analysis_failed")
