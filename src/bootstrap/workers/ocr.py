from temporalio.client import Client
from temporalio.worker import Worker

from src.infra.temporal.config import OcrWorkerConfig
from src.infra.temporal.queues import OCR_CLOUD_TASK_QUEUE, OCR_LOCAL_TASK_QUEUE

from .runtime import serve_workers


def _ocr_activities():
    from src.infra.temporal.activities import ocr

    return [
        ocr.resolve_ocr_provider,
        ocr.recognize_image,
        ocr.finalize_ocr,
        ocr.stage_ocr,
        ocr.publish_ocr,
        ocr.purge_processing_workspace_activity,
    ]


def create_ocr_local_worker(client: Client, *, config: OcrWorkerConfig) -> Worker:
    from src.infra.temporal.workflows.ocr import OcrWorkflow

    return Worker(
        client,
        task_queue=OCR_LOCAL_TASK_QUEUE,
        workflows=[OcrWorkflow],
        activities=_ocr_activities(),
        max_concurrent_activities=config.max_concurrent_activities,
        max_concurrent_workflow_tasks=config.max_concurrent_workflow_tasks,
        graceful_shutdown_timeout=config.graceful_shutdown_timeout,
    )


def create_ocr_cloud_worker(client: Client, *, config: OcrWorkerConfig) -> Worker:
    from src.infra.temporal.workflows.ocr import OcrWorkflow

    return Worker(
        client,
        task_queue=OCR_CLOUD_TASK_QUEUE,
        workflows=[OcrWorkflow],
        activities=_ocr_activities(),
        max_concurrent_activities=config.max_concurrent_activities,
        max_concurrent_workflow_tasks=config.max_concurrent_workflow_tasks,
        graceful_shutdown_timeout=config.graceful_shutdown_timeout,
    )


async def run_ocr_local_worker(client: Client) -> None:
    from src.infra.temporal.dependencies.ocr import ocr_deps_scope

    config = OcrWorkerConfig()

    async with ocr_deps_scope():
        await serve_workers(create_ocr_local_worker(client, config=config))


async def run_ocr_cloud_worker(client: Client) -> None:
    from src.infra.temporal.dependencies.ocr import ocr_deps_scope

    config = OcrWorkerConfig()

    async with ocr_deps_scope():
        await serve_workers(create_ocr_cloud_worker(client, config=config))


__all__ = [
    "create_ocr_cloud_worker",
    "create_ocr_local_worker",
    "run_ocr_cloud_worker",
    "run_ocr_local_worker",
]
