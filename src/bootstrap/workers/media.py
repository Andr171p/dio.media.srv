"""Локальный / e2e helper: core + storage + security в одном процессе.

В production каждый queue — отдельный pod (`core` / `storage` / `security`).
"""

from temporalio.client import Client
from temporalio.worker import Worker

from src.bootstrap.schedules import ensure_schedules
from src.infra.temporal.config import TemporalConfig

from .core import create_core_worker
from .runtime import serve_workers
from .security import create_security_worker
from .storage import create_storage_worker


def create_media_workers(client: Client, *, config: TemporalConfig) -> tuple[Worker, Worker, Worker]:
    return (
        create_core_worker(client, config=config),
        create_storage_worker(client, config=config),
        create_security_worker(client, config=config),
    )


async def run_media_workers(client: Client) -> None:
    from src.infra.temporal.dependencies.media import media_deps_scope

    config = TemporalConfig()

    await ensure_schedules(client)

    async with media_deps_scope():
        await serve_workers(*create_media_workers(client, config=config))


__all__ = ["create_media_workers", "run_media_workers"]
