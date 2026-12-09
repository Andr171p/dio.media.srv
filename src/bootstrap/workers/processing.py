from datetime import timedelta

from temporalio.client import Client
from temporalio.worker import Worker

from src.infra.temporal.queues import PROCESSING_TASK_QUEUE

from .runtime import serve_worker


async def run_processing_worker(client: Client) -> None:
    from src.infra.temporal.activities import processing
    from src.infra.temporal.dependencies.processing import processing_deps_scope

    async with processing_deps_scope():
        worker = Worker(
            client,
            task_queue=PROCESSING_TASK_QUEUE,
            activities=[
                processing.start_processing,
                processing.fail_processing,
                processing.request_processing_cancellation,
                processing.confirm_processing_cancellation,
            ],
            max_concurrent_activities=32,
            graceful_shutdown_timeout=timedelta(seconds=30),
        )
        await serve_worker(worker)
