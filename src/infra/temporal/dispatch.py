from uuid import UUID

from temporalio.client import Client
from temporalio.common import WorkflowIDReusePolicy
from temporalio.exceptions import WorkflowAlreadyStartedError

from .names import WorkflowName
from .queues import TRANSCRIPTION_TASK_QUEUE

WORKFLOW_ROUTES: dict[str, tuple[str, str]] = {
    "transcribe": (WorkflowName.TRANSCRIPTION, TRANSCRIPTION_TASK_QUEUE),
}


def processing_workflow_id(job_id: UUID) -> str:
    return f"processing:{job_id}"


async def start_processing_workflow(job_id: UUID, operation: str, *, client: Client) -> None:
    workflow_name, task_queue = WORKFLOW_ROUTES[operation]

    try:
        await client.start_workflow(
            workflow_name,
            job_id,
            id=processing_workflow_id(job_id),
            task_queue=task_queue,
            id_reuse_policy=WorkflowIDReusePolicy.REJECT_DUPLICATE,
        )
    except WorkflowAlreadyStartedError:
        return


async def cancel_processing_workflow(job_id: UUID, *, client: Client) -> None:
    handle = client.get_workflow_handle(processing_workflow_id(job_id))
    await handle.cancel()
