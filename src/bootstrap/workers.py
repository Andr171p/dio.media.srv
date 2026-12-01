import asyncio

from temporalio.client import Client
from temporalio.worker import Worker

from src.bootstrap.observability import process_observability
from src.bootstrap.schedules import ensure_schedules
from src.infra.temporal.activities import deletion as deletion_activities
from src.infra.temporal.activities import ingestion as ingestion_activities
from src.infra.temporal.activities import maintenance as maintenance_activities
from src.infra.temporal.activities import security as security_activities
from src.infra.temporal.client import connect
from src.infra.temporal.config import TemporalConfig
from src.infra.temporal.dependencies import worker_deps_scope
from src.infra.temporal.queues import CORE_QUEUE, SECURITY_QUEUE, STORAGE_QUEUE
from src.infra.temporal.workflows import AssetDeletionWorkflow, AssetIngestionWorkflow, ExpireUploadsWorkflow


def create_workers(client: Client, *, config: TemporalConfig) -> tuple[Worker, Worker, Worker]:
    max_concurrent_activities = config.max_concurrent_activities
    graceful_shutdown_timeout = config.graceful_shutdown_timeout

    core_worker = Worker(
        client,
        task_queue=CORE_QUEUE,
        workflows=[
            AssetIngestionWorkflow,
            AssetDeletionWorkflow,
            ExpireUploadsWorkflow,
        ],
        activities=[
            ingestion_activities.accept,
            ingestion_activities.record_failure,
            security_activities.apply_report,
            deletion_activities.prepare,
            deletion_activities.complete,
            maintenance_activities.expire_uploads,
        ],
        max_concurrent_activities=max_concurrent_activities,
        graceful_shutdown_timeout=graceful_shutdown_timeout,
    )

    storage_worker = Worker(
        client,
        task_queue=STORAGE_QUEUE,
        activities=[
            ingestion_activities.finalize,
            deletion_activities.delete_objects,
        ],
        max_concurrent_activities=max_concurrent_activities,
        graceful_shutdown_timeout=graceful_shutdown_timeout,
    )

    security_worker = Worker(
        client,
        task_queue=SECURITY_QUEUE,
        activities=[
            security_activities.scan,
        ],
        max_concurrent_activities=max_concurrent_activities,
        graceful_shutdown_timeout=graceful_shutdown_timeout,
    )

    return core_worker, storage_worker, security_worker


async def run_workers(*, config: TemporalConfig | None = None) -> None:
    temporal_config = config or TemporalConfig()
    client = await connect(temporal_config)

    await ensure_schedules(client)

    async with worker_deps_scope():
        workers = create_workers(client, config=temporal_config)
        await asyncio.gather(*(worker.run() for worker in workers))


async def main() -> None:
    await run_workers()


if __name__ == "__main__":
    with process_observability():
        asyncio.run(main())


__all__ = ["create_workers", "main", "run_workers"]
