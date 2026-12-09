from temporalio.client import Client
from temporalio.worker import Worker

from src.infra.temporal.config import TemporalConfig
from src.infra.temporal.queues import SECURITY_QUEUE

from .runtime import serve_workers


def create_security_worker(client: Client, *, config: TemporalConfig) -> Worker:
    return Worker(
        client,
        task_queue=SECURITY_QUEUE,
        activities=_security_activities(),
        max_concurrent_activities=config.max_concurrent_activities,
        graceful_shutdown_timeout=config.graceful_shutdown_timeout,
    )


async def run_security_worker(client: Client) -> None:
    from src.infra.temporal.dependencies.media import media_deps_scope

    config = TemporalConfig()

    async with media_deps_scope():
        await serve_workers(create_security_worker(client, config=config))


def _security_activities() -> list:
    from src.infra.temporal.activities import security as security_activities

    return [security_activities.scan]


__all__ = ["create_security_worker", "run_security_worker"]
