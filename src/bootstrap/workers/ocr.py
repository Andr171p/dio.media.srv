from temporalio.client import Client
from temporalio.worker import Worker

from src.infra.temporal.config import OcrWorkerConfig
from src.infra.temporal.queues import OCR_CLOUD_TASK_QUEUE, OCR_LOCAL_TASK_QUEUE

from .runtime import serve_workers


def create_ocr_local_worker(client: Client, *, config: OcrWorkerConfig) -> Worker:
    from src.infra.temporal.activities import ocr

    return Worker(
        client,
        task_queue=OCR_LOCAL_TASK_QUEUE,
        activities=[ocr.execute_ocr_batch],
        max_concurrent_activities=config.max_concurrent_activities,
        graceful_shutdown_timeout=config.graceful_shutdown_timeout,
    )


def create_ocr_cloud_worker(client: Client, *, config: OcrWorkerConfig) -> Worker:
    from src.infra.temporal.activities import ocr

    return Worker(
        client,
        task_queue=OCR_CLOUD_TASK_QUEUE,
        activities=[ocr.execute_ocr_batch],
        max_concurrent_activities=config.max_concurrent_activities,
        graceful_shutdown_timeout=config.graceful_shutdown_timeout,
    )


async def run_ocr_local_worker(client: Client) -> None:
    from src.infra.temporal.dependencies.ocr import ocr_deps_scope

    config = OcrWorkerConfig()

    async with ocr_deps_scope(mode="local"):
        await serve_workers(create_ocr_local_worker(client, config=config))


async def run_ocr_cloud_worker(client: Client) -> None:
    from src.infra.temporal.dependencies.ocr import ocr_deps_scope

    config = OcrWorkerConfig()

    async with ocr_deps_scope(mode="cloud"):
        await serve_workers(create_ocr_cloud_worker(client, config=config))


__all__ = [
    "create_ocr_cloud_worker",
    "create_ocr_local_worker",
    "run_ocr_cloud_worker",
    "run_ocr_local_worker",
]
