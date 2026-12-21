from temporalio.client import Client
from temporalio.worker import Worker

from src.infra.temporal.config import VisionWorkerConfig
from src.infra.temporal.queues import VISION_TASK_QUEUE

from .runtime import serve_workers


def create_vision_worker(client: Client, *, config: VisionWorkerConfig) -> Worker:
    from src.infra.temporal.activities import vision

    return Worker(
        client,
        task_queue=VISION_TASK_QUEUE,
        activities=[vision.execute_vision_batch],
        max_concurrent_activities=config.max_concurrent_activities,
        graceful_shutdown_timeout=config.graceful_shutdown_timeout,
    )


async def run_vision_worker(client: Client) -> None:
    from src.infra.temporal.dependencies.vision import vision_deps_scope

    config = VisionWorkerConfig()

    async with vision_deps_scope():
        await serve_workers(create_vision_worker(client, config=config))


__all__ = ["create_vision_worker", "run_vision_worker"]
