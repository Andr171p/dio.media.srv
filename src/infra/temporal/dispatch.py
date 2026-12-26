from uuid import UUID

from temporalio.client import Client
from temporalio.common import WorkflowIDReusePolicy
from temporalio.exceptions import WorkflowAlreadyStartedError
from temporalio.service import RPCError, RPCStatusCode

from .names import WorkflowName
from .queues import PROCESSING_TASK_QUEUE

WORKFLOW_ROUTES: dict[str, tuple[str, str]] = {
    "transcribe": (WorkflowName.TRANSCRIPTION, PROCESSING_TASK_QUEUE),
    "ocr": (WorkflowName.OCR, PROCESSING_TASK_QUEUE),
    "vision": (WorkflowName.VISION, PROCESSING_TASK_QUEUE),
    "video_analysis": (WorkflowName.VIDEO_ANALYSIS, PROCESSING_TASK_QUEUE),
    "frame_extraction": (WorkflowName.FRAME_EXTRACTION, PROCESSING_TASK_QUEUE),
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
    """Идемпотентная отмена для outbox redelivery (missing / already finished workflow)"""

    handle = client.get_workflow_handle(processing_workflow_id(job_id))

    try:
        await handle.cancel()
    except RPCError as exc:
        # NOT_FOUND: never started / already gone. FAILED_PRECONDITION: terminal execution.
        if exc.status in {RPCStatusCode.NOT_FOUND, RPCStatusCode.FAILED_PRECONDITION}:
            return
        raise
