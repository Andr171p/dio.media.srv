"""Frame extraction processing workflow."""

from datetime import timedelta
from uuid import UUID

from temporalio import workflow

with workflow.unsafe.imports_passed_through():
    from src.infra.temporal.contracts import FinalizedJobOutput
    from src.infra.temporal.names import ActivityName, WorkflowName
    from src.infra.temporal.policies import STORAGE_RETRY
    from src.infra.temporal.queues import VIDEO_TASK_QUEUE

    from .processing import run_processing_lifecycle, stage_and_publish


@workflow.defn(name=WorkflowName.FRAME_EXTRACTION)
class FrameExtractionWorkflow:
    @workflow.run
    async def run(self, job_id: UUID) -> None:
        async def _body() -> None:
            finalized = await workflow.execute_activity(
                ActivityName.EXTRACT_FRAMES,
                job_id,
                result_type=FinalizedJobOutput,
                task_queue=VIDEO_TASK_QUEUE,
                start_to_close_timeout=timedelta(minutes=30),
                schedule_to_close_timeout=timedelta(hours=2),
                heartbeat_timeout=timedelta(seconds=30),
                cancellation_type=workflow.ActivityCancellationType.WAIT_CANCELLATION_COMPLETED,
                retry_policy=STORAGE_RETRY,
            )
            await stage_and_publish(job_id, result=finalized.summary, artifacts=finalized.artifacts)

        await run_processing_lifecycle(job_id, _body, default_error_code="frame_extraction_failed")
