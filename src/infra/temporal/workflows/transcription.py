"""Transcription processing workflow."""

from datetime import timedelta
from uuid import UUID

from temporalio import workflow

with workflow.unsafe.imports_passed_through():
    from src.domain.processing.types import JsonObject
    from src.infra.temporal.contracts import ArtifactStageSpec, TranscriptionPlan
    from src.infra.temporal.names import ActivityName, WorkflowName
    from src.infra.temporal.policies import DEFAULT_RETRY_POLICY
    from src.infra.temporal.queues import PROCESSING_TASK_QUEUE

    from .capabilities import execute_transcription_branch
    from .processing import run_processing_lifecycle, stage_and_publish


@workflow.defn(name=WorkflowName.TRANSCRIPTION)
class TranscriptionWorkflow:
    @workflow.run
    async def run(self, job_id: UUID) -> None:
        async def _body() -> None:
            plan = await workflow.execute_activity(
                ActivityName.BUILD_TRANSCRIPTION_PLAN,
                job_id,
                result_type=TranscriptionPlan,
                task_queue=PROCESSING_TASK_QUEUE,
                start_to_close_timeout=timedelta(seconds=30),
                schedule_to_close_timeout=timedelta(minutes=5),
                retry_policy=DEFAULT_RETRY_POLICY,
            )

            await execute_transcription_branch(plan, best_effort=False)

            summary = await workflow.execute_activity(
                ActivityName.FINALIZE_TRANSCRIPTION,
                job_id,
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
                artifacts=(ArtifactStageSpec(artifact_type="transcript", filename="transcript.json"),),
            )

        await run_processing_lifecycle(job_id, _body, default_error_code="transcription_failed")
