from typing import Any

from temporalio.client import Client
from temporalio.worker import Worker

from src.infra.temporal.config import TemporalConfig
from src.infra.temporal.queues import STORAGE_QUEUE

from .runtime import serve_workers


def create_storage_worker(client: Client, *, config: TemporalConfig) -> Worker:
    return Worker(
        client,
        task_queue=STORAGE_QUEUE,
        activities=_storage_activities(),
        max_concurrent_activities=config.max_concurrent_activities,
        graceful_shutdown_timeout=config.graceful_shutdown_timeout,
    )


async def run_storage_worker(client: Client) -> None:
    from src.infra.temporal.dependencies.media import media_deps_scope

    config = TemporalConfig()

    async with media_deps_scope():
        await serve_workers(create_storage_worker(client, config=config))


def _storage_activities() -> list[Any]:
    from src.infra.temporal.activities import deletion as deletion_activities
    from src.infra.temporal.activities import ingestion as ingestion_activities

    return [
        ingestion_activities.finalize,
        deletion_activities.delete_objects,
        deletion_activities.purge_processing_workspace_activity,
    ]


__all__ = ["create_storage_worker", "run_storage_worker"]
