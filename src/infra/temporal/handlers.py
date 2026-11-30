from datetime import timedelta

from temporalio.client import Client
from temporalio.common import WorkflowIDConflictPolicy, WorkflowIDReusePolicy
from temporalio.exceptions import WorkflowAlreadyStartedError

from src.domain.uploads.events import UploadCompletionRequested

from .contracts import IngestionInput
from .queues import CORE_QUEUE
from .workflows import AssetIngestionWorkflow


async def handle_upload_completion_requested(event: UploadCompletionRequested, *, client: Client) -> None:
    try:
        await client.start_workflow(
            AssetIngestionWorkflow.run,
            IngestionInput(upload_id=event.upload_id),
            id=f"media:ingestion:{event.upload_id}:0",
            task_queue=CORE_QUEUE,
            id_reuse_policy=WorkflowIDReusePolicy.REJECT_DUPLICATE,
            id_conflict_policy=WorkflowIDConflictPolicy.FAIL,
            execution_timeout=timedelta(hours=24),
        )
    except WorkflowAlreadyStartedError:
        return
