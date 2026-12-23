"""OCR processing workflow."""

from datetime import timedelta
from uuid import UUID

from temporalio import workflow
from temporalio.exceptions import ApplicationError

with workflow.unsafe.imports_passed_through():
    from src.domain.processing.types import JsonObject
    from src.infra.temporal.contracts import ArtifactStageSpec, FinalizeInferenceInput, OcrBatch
    from src.infra.temporal.names import ActivityName, WorkflowName
    from src.infra.temporal.policies import DEFAULT_RETRY_POLICY, OCR_LOCAL_RETRY_POLICY
    from src.infra.temporal.queues import OCR_CLOUD_TASK_QUEUE, OCR_LOCAL_TASK_QUEUE, PROCESSING_TASK_QUEUE

    from .capabilities import execute_batched_capability, image_batches
    from .processing import run_processing_lifecycle, stage_and_publish


@workflow.defn(name=WorkflowName.OCR)
class OcrWorkflow:
    @workflow.run
    async def run(self, job_id: UUID) -> None:
        async def _body() -> None:
            batch = await workflow.execute_activity(
                ActivityName.BUILD_OCR_TASK,
                job_id,
                result_type=OcrBatch,
                task_queue=PROCESSING_TASK_QUEUE,
                start_to_close_timeout=timedelta(seconds=30),
                schedule_to_close_timeout=timedelta(minutes=5),
                retry_policy=DEFAULT_RETRY_POLICY,
            )

            is_local = batch.execution.model.provider == "rapidocr"
            queue = OCR_LOCAL_TASK_QUEUE if is_local else OCR_CLOUD_TASK_QUEUE
            retry_policy = OCR_LOCAL_RETRY_POLICY if is_local else DEFAULT_RETRY_POLICY

            outcomes = await execute_batched_capability(
                batch.items,
                adapter=image_batches(batch),
                activity_name=ActivityName.EXECUTE_OCR_BATCH,
                task_queue=queue,
                max_attempts=1 if is_local else 3,
                start_to_close_timeout=timedelta(minutes=10),
                retry_policy=retry_policy,
            )
            ref = outcomes[batch.items[0].step].result_ref(job_id)
            if ref is None:
                raise ApplicationError("OCR inference produced no result", type="ocr_failed", non_retryable=True)

            summary = await workflow.execute_activity(
                ActivityName.FINALIZE_OCR,
                FinalizeInferenceInput(job_id=job_id, result_ref=ref),
                result_type=dict,
                task_queue=PROCESSING_TASK_QUEUE,
                start_to_close_timeout=timedelta(minutes=3),
                schedule_to_close_timeout=timedelta(minutes=10),
                cancellation_type=workflow.ActivityCancellationType.WAIT_CANCELLATION_COMPLETED,
                retry_policy=DEFAULT_RETRY_POLICY,
            )
            result_payload: JsonObject = summary
            await stage_and_publish(
                job_id,
                result=result_payload,
                artifacts=(ArtifactStageSpec(artifact_type="ocr", filename="ocr.json"),),
            )

        await run_processing_lifecycle(job_id, _body, default_error_code="ocr_failed")
