from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator, Sequence
from contextlib import AsyncExitStack, asynccontextmanager
from datetime import timedelta
from typing import Any
from uuid import UUID

from ddf.application.events import EventPublisher
from ddf.application.outbox import OutboxConfig
from ddf.application.outbox.processor import OutboxProcessor
from ddf.domain.events import Event
from ddf.infra.outbox.sqlalchemy import SqlAlchemyOutboxStore
from ddf.infra.s3 import S3Client
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from temporalio.client import Client
from temporalio.testing import WorkflowEnvironment

from src.application.deletion.config import DeletionConfig
from src.bootstrap.workers import create_workers
from src.domain.assets.events import AssetDeletionRequested
from src.domain.uploads.events import UploadCompletionRequested
from src.infra.outbox import OUTBOX_CHANNEL
from src.infra.temporal import dependencies as deps_mod
from src.infra.temporal.activities import deletion as deletion_activities
from src.infra.temporal.activities import ingestion as ingestion_activities
from src.infra.temporal.activities import security as security_activities
from src.infra.temporal.config import TemporalConfig
from src.infra.temporal.dependencies import WorkerDeps
from src.infra.temporal.handlers import (
    handle_asset_deletion_requested,
    handle_upload_completion_requested,
)
from tests.factories.security import FakeMalwareScanner


def _ensure_event_modules_imported() -> None:
    # Registers event types for OutboxProcessor.deserialize_event.
    import src.domain.assets.events  # noqa: F401
    import src.domain.uploads.events  # noqa: F401


def make_temporal_publisher(client: Client) -> EventPublisher:
    async def publish(events: Sequence[Event]) -> None:
        for event in events:
            if isinstance(event, UploadCompletionRequested):
                await handle_upload_completion_requested(event, client=client)
            elif isinstance(event, AssetDeletionRequested):
                await handle_asset_deletion_requested(event, client=client)

    return publish


async def drain_outbox(
    database: async_sessionmaker[AsyncSession],
    client: Client,
    *,
    max_rounds: int = 50,
) -> int:
    """Processes pending outbox messages until idle. Returns total processed count.

    Retries when host/Postgres clock skew leaves rows with available_at > now().
    """
    from sqlalchemy import text

    _ensure_event_modules_imported()
    publisher = make_temporal_publisher(client)
    processed_total = 0

    for _ in range(max_rounds):
        async with database() as session:
            # Host clock can be ahead of the Postgres container; nudge readiness.
            await session.execute(
                text(
                    "UPDATE outbox_messages SET available_at = now() "
                    "WHERE processed_at IS NULL AND failed_at IS NULL "
                    "AND available_at > now()"
                ),
            )
            await session.commit()

        async with database() as session:
            outbox = SqlAlchemyOutboxStore(session, notify_channel=OUTBOX_CHANNEL)
            processor = OutboxProcessor(session, outbox, publisher, config=OutboxConfig())
            processed = await processor.process()

            failed = await session.execute(
                text(
                    "SELECT type_, last_error FROM outbox_messages "
                    "WHERE failed_at IS NOT NULL AND processed_at IS NULL "
                    "ORDER BY occurred_on, id",
                ),
            )
            failures = list(failed.all())

            pending = await session.execute(
                text(
                    "SELECT COUNT(*) FROM outbox_messages "
                    "WHERE processed_at IS NULL AND failed_at IS NULL"
                ),
            )
            pending_count = int(pending.scalar_one())

        processed_total += processed
        if failures:
            details = "; ".join(f"{row[0]}: {row[1]}" for row in failures)
            raise AssertionError(f"Outbox messages failed: {details}")
        if processed == 0 and pending_count == 0:
            return processed_total
        if processed == 0 and pending_count > 0:
            await asyncio.sleep(0.05)
            continue

    raise AssertionError(f"Outbox did not drain after {max_rounds} rounds")


@asynccontextmanager
async def media_execution_plane(
    *,
    database: async_sessionmaker[AsyncSession],
    s3_client: S3Client,
    scanner: Any,
    temporal_env: WorkflowEnvironment,
    deletion_grace: timedelta = timedelta(0),
) -> AsyncIterator[Client]:
    """Runs real Temporal workers with test DB/S3/scanner against time-skipping env."""
    client = temporal_env.client
    exit_stack = AsyncExitStack()
    worker_deps = WorkerDeps(sessionmaker=database, _exit_stack=exit_stack)
    deletion_config = DeletionConfig(cleanup_grace_period=deletion_grace)

    def _get_deps() -> WorkerDeps:
        return worker_deps

    patches: list[tuple[Any, str, Any]] = [
        (deps_mod, "storage", s3_client),
        (deps_mod, "multipart_storage", s3_client),
        (deps_mod, "scanner", scanner),
        (deps_mod, "deletion_config", deletion_config),
        (deps_mod, "get_worker_deps", _get_deps),
        (ingestion_activities, "storage", s3_client),
        (ingestion_activities, "multipart_storage", s3_client),
        (ingestion_activities, "get_worker_deps", _get_deps),
        (security_activities, "storage", s3_client),
        (security_activities, "scanner", scanner),
        (security_activities, "get_worker_deps", _get_deps),
        (deletion_activities, "storage", s3_client),
        (deletion_activities, "multipart_storage", s3_client),
        (deletion_activities, "deletion_config", deletion_config),
        (deletion_activities, "get_worker_deps", _get_deps),
    ]
    # maintenance.expire_uploads also uses get_worker_deps
    from src.infra.temporal.activities import maintenance as maintenance_activities

    patches.append((maintenance_activities, "get_worker_deps", _get_deps))

    originals = [(target, name, getattr(target, name)) for target, name, _ in patches]
    for target, name, value in patches:
        setattr(target, name, value)

    workers = create_workers(client, config=TemporalConfig())
    try:
        async with AsyncExitStack() as stack:
            for worker in workers:
                await stack.enter_async_context(worker)
            yield client
    finally:
        for target, name, value in originals:
            setattr(target, name, value)
        await worker_deps.close()


async def await_ingestion(client: Client, upload_id: UUID) -> None:
    handle = client.get_workflow_handle(f"media:ingestion:{upload_id}:0")
    await handle.result()


async def force_cleanup_due(
    database: async_sessionmaker[AsyncSession],
    asset_id: UUID,
) -> None:
    """Sets upload.expires_at in the past so prepare_deletion is immediately due.

    Temporal time-skipping advances workflow.now() through the grace sleep, but
    delete_asset_objects still gates on wall-clock datetime.now() vs expires_at.
    """
    from sqlalchemy import text

    async with database() as session:
        await session.execute(
            text(
                "UPDATE upload_sessions SET expires_at = now() - interval '1 hour' "
                "WHERE asset_id = :asset_id"
            ),
            {"asset_id": asset_id},
        )
        await session.commit()


async def await_deletion(client: Client, asset_id: UUID) -> None:
    handle = client.get_workflow_handle(f"media:deletion:{asset_id}:0")
    await handle.result()


async def run_deletion(
    database: async_sessionmaker[AsyncSession],
    client: Client,
    asset_id: UUID,
) -> None:
    """Drains deletion outbox and waits for AssetDeletionWorkflow to finish."""
    await force_cleanup_due(database, asset_id)
    await drain_outbox(database, client)
    await await_deletion(client, asset_id)


class HangableScanner(FakeMalwareScanner):
    """Blocks inside scan until release() is called."""

    def __init__(self, **kwargs) -> None:
        super().__init__(**kwargs)
        self.entered = asyncio.Event()
        self._release = asyncio.Event()

    def release(self) -> None:
        self._release.set()

    async def scan(self, stream, *, size_bytes: int):
        self.entered.set()
        await self._release.wait()
        return await super().scan(stream, size_bytes=size_bytes)


class FlakyScanner(FakeMalwareScanner):
    """Fails the first ``fail_times`` scans, then behaves like FakeMalwareScanner."""

    def __init__(self, *, fail_times: int, error: BaseException | None = None, **kwargs) -> None:
        super().__init__(**kwargs)
        self.fail_times = fail_times
        self.error = error or RuntimeError("scanner unavailable")

    async def scan(self, stream, *, size_bytes: int):
        if self.calls < self.fail_times:
            self.calls += 1
            raise self.error
        return await super().scan(stream, size_bytes=size_bytes)


@asynccontextmanager
async def fail_after_success(target: Any, attr: str, *, times: int = 1):
    """Runs the real coroutine, then raises once (simulates crash after side effect)."""
    original = getattr(target, attr)
    remaining = times

    async def wrapper(*args, **kwargs):
        nonlocal remaining
        result = await original(*args, **kwargs)
        if remaining > 0:
            remaining -= 1
            raise RuntimeError(f"simulated crash after {attr}")
        return result

    setattr(target, attr, wrapper)
    try:
        yield
    finally:
        setattr(target, attr, original)
