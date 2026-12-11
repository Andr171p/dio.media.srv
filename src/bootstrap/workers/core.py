from typing import Any

from temporalio.client import Client
from temporalio.worker import Worker

from src.bootstrap.schedules import ensure_schedules
from src.infra.temporal.config import TemporalConfig
from src.infra.temporal.queues import CORE_QUEUE
from src.infra.temporal.workflows import AssetDeletionWorkflow, AssetIngestionWorkflow, ExpireUploadsWorkflow

from .runtime import serve_workers


def create_core_worker(client: Client, *, config: TemporalConfig) -> Worker:
    return Worker(
        client,
        task_queue=CORE_QUEUE,
        workflows=[
            AssetIngestionWorkflow,
            AssetDeletionWorkflow,
            ExpireUploadsWorkflow,
        ],
        activities=_core_activities(),
        max_concurrent_activities=config.max_concurrent_activities,
        graceful_shutdown_timeout=config.graceful_shutdown_timeout,
    )


async def run_core_worker(client: Client) -> None:
    from src.infra.temporal.dependencies.media import media_deps_scope

    config = TemporalConfig()

    await ensure_schedules(client)

    async with media_deps_scope():
        await serve_workers(create_core_worker(client, config=config))


def _core_activities() -> list[Any]:
    from src.infra.temporal.activities import deletion as deletion_activities
    from src.infra.temporal.activities import ingestion as ingestion_activities
    from src.infra.temporal.activities import maintenance as maintenance_activities
    from src.infra.temporal.activities import security as security_activities

    return [
        ingestion_activities.accept,
        ingestion_activities.record_failure,
        security_activities.resolve_scan_target,
        security_activities.apply_report,
        deletion_activities.prepare,
        deletion_activities.complete,
        maintenance_activities.expire_uploads,
    ]


__all__ = ["create_core_worker", "run_core_worker"]
