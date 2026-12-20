"""OCR processing workflow."""

from uuid import UUID

from temporalio import workflow

with workflow.unsafe.imports_passed_through():
    from src.application.ocr.dtos import OcrTask
    from src.infra.temporal.contracts import ArtifactStageSpec
    from src.infra.temporal.names import ActivityName, WorkflowName
    from src.infra.temporal.policies import DEFAULT_RETRY_POLICY
    from src.infra.temporal.queues import OCR_CLOUD_TASK_QUEUE, OCR_LOCAL_TASK_QUEUE, PROCESSING_TASK_QUEUE

    from .capabilities import execute_batched_capability
    from .processing import run_processing_lifecycle, stage_and_publish


@workflow.defn(name=WorkflowName.OCR)
class OcrWorkflow:
    @workflow.run
    async def run(self, job_id: UUID) -> None:
        async def _body() -> None:
            task = await workflow.execute_activity(
                ActivityName.BUILD_OCR_TASK,
                job_id,
                result_type=OcrTask,
                task_queue=PROCESSING_TASK_QUEUE,
                retry_policy=DEFAULT_RETRY_POLICY,
            )

            queue = OCR_LOCAL_TASK_QUEUE if task.target.model.provider == "rapidocr" else OCR_CLOUD_TASK_QUEUE

            outcomes = await execute_batched_capability(
                (task,),
                activity_name=ActivityName.EXECUTE_OCR_BATCH,
                task_queue=queue,
                max_attempts=1 if queue == OCR_LOCAL_TASK_QUEUE else 3,
                retry_policy=DEFAULT_RETRY_POLICY,
            )
            ref = outcomes[task.target.step].ref

            summary = await workflow.execute_activity(
                ActivityName.FINALIZE_OCR,
                args=[job_id, ref],
                task_queue=PROCESSING_TASK_QUEUE,
                retry_policy=DEFAULT_RETRY_POLICY,
            )
            await stage_and_publish(
                job_id,
                result=summary,
                artifacts=(ArtifactStageSpec(artifact_type="ocr", filename="ocr.json"),),
            )

        await run_processing_lifecycle(job_id, _body, default_error_code="ocr_failed")
