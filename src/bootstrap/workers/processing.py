from temporalio.client import Client
from temporalio.worker import Worker

from src.infra.temporal.queues import PROCESSING_TASK_QUEUE

from .config import ProcessingWorkerConfig
from .runtime import serve_workers


def create_processing_worker(client: Client, *, config: ProcessingWorkerConfig) -> Worker:
    from src.infra.temporal.activities import processing

    return Worker(
        client,
        task_queue=PROCESSING_TASK_QUEUE,
        activities=[
            processing.start_processing,
            processing.fail_processing,
            processing.request_processing_cancellation,
            processing.confirm_processing_cancellation,
        ],
        max_concurrent_activities=config.max_concurrent_activities,
        graceful_shutdown_timeout=config.graceful_shutdown_timeout,
    )


async def run_processing_worker(client: Client) -> None:
    from src.infra.temporal.dependencies.processing import processing_deps_scope

    config = ProcessingWorkerConfig()

    async with processing_deps_scope():
        await serve_workers(create_processing_worker(client, config=config))


__all__ = ["create_processing_worker", "run_processing_worker"]
