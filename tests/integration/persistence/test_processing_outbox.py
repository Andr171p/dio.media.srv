from __future__ import annotations

from datetime import UTC, datetime
from unittest.mock import AsyncMock

import pytest
from ddf.application.outbox import save_events_to_outbox
from ddf.infra.outbox.sqlalchemy import SqlAlchemyOutboxStore
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from src.domain.processing import logic
from src.infra.database.repositories import SqlAlchemyProcessingJobRepository
from src.infra.outbox import OUTBOX_CHANNEL
from tests.integration.conftest import persist_asset
from tests.integration.helpers import count_rows
from tests.integration.persistence.conftest import read_processing_job
from tests.support.factories.assets import build_ready_asset

pytestmark = pytest.mark.integration

EVENT_CREATED = "media.processing.job.created"


async def test_commit_persists_job_and_processing_job_created_outbox_row(
    database: async_sessionmaker[AsyncSession],
) -> None:
    asset = build_ready_asset()
    await persist_asset(database, asset)
    now = datetime.now(UTC)

    job = logic.create_processing_job(
        asset_id=asset.id,
        scope=asset.scope,
        operation="transcribe",
        schema_version=1,
        processor_version="1",
        result_version=1,
        spec={"profile": "accurate"},
        execution={},
        fingerprint="outbox-commit",
        now=now,
    )

    async with database() as session:
        outbox = SqlAlchemyOutboxStore(session, notify_channel=OUTBOX_CHANNEL)
        await SqlAlchemyProcessingJobRepository(session).create(job)
        await save_events_to_outbox(outbox, job)
        await session.commit()

    loaded = await read_processing_job(database, job.id)
    assert loaded is not None

    async with database() as session:
        rows = await session.execute(
            text("SELECT type_, payload FROM outbox_messages ORDER BY id"),
        )
        records = rows.all()

    assert len(records) == 1
    assert records[0][0] == EVENT_CREATED
    assert records[0][1]["job_id"] == str(job.id)


async def test_start_persists_processing_job_started_with_public_payload(
    database: async_sessionmaker[AsyncSession],
) -> None:
    asset = build_ready_asset()
    await persist_asset(database, asset)
    now = datetime.now(UTC)

    job = logic.create_processing_job(
        asset_id=asset.id,
        scope=asset.scope,
        operation="ocr",
        schema_version=1,
        processor_version="1",
        result_version=1,
        spec={},
        execution={},
        fingerprint="outbox-started",
        now=now,
    )

    async with database() as session:
        repo = SqlAlchemyProcessingJobRepository(session)
        outbox = SqlAlchemyOutboxStore(session, notify_channel=OUTBOX_CHANNEL)
        await repo.create(job)
        await save_events_to_outbox(outbox, job)
        await session.commit()

    job.start(now=now)

    async with database() as session:
        repo = SqlAlchemyProcessingJobRepository(session)
        outbox = SqlAlchemyOutboxStore(session, notify_channel=OUTBOX_CHANNEL)
        await repo.update(job)
        await save_events_to_outbox(outbox, job)
        await session.commit()

    async with database() as session:
        rows = await session.execute(
            text("SELECT type_, payload FROM outbox_messages ORDER BY id"),
        )
        records = rows.all()

    assert [record[0] for record in records] == [
        "media.processing.job.created",
        "media.processing.job.started",
    ]
    payload = records[1][1]
    assert payload["job_id"] == str(job.id)
    assert payload["asset_id"] == str(asset.id)
    assert payload["namespace"] == asset.scope.namespace
    assert payload["operation"] == "ocr"
    assert "spec" not in payload
    assert "result" not in payload


async def test_complete_persists_processing_job_succeeded_with_public_payload(
    database: async_sessionmaker[AsyncSession],
) -> None:
    asset = build_ready_asset()
    await persist_asset(database, asset)
    now = datetime.now(UTC)

    job = logic.create_processing_job(
        asset_id=asset.id,
        scope=asset.scope,
        operation="ocr",
        schema_version=1,
        processor_version="1",
        result_version=1,
        spec={},
        execution={},
        fingerprint="outbox-succeeded",
        now=now,
    )

    async with database() as session:
        repo = SqlAlchemyProcessingJobRepository(session)
        outbox = SqlAlchemyOutboxStore(session, notify_channel=OUTBOX_CHANNEL)
        await repo.create(job)
        await save_events_to_outbox(outbox, job)
        await session.commit()

    job.start(now=now)

    async with database() as session:
        repo = SqlAlchemyProcessingJobRepository(session)
        outbox = SqlAlchemyOutboxStore(session, notify_channel=OUTBOX_CHANNEL)
        await repo.update(job)
        await save_events_to_outbox(outbox, job)
        await session.commit()

    job.complete(result={"text": "ok"}, artifacts=(), now=now)

    async with database() as session:
        repo = SqlAlchemyProcessingJobRepository(session)
        outbox = SqlAlchemyOutboxStore(session, notify_channel=OUTBOX_CHANNEL)
        await repo.update(job)
        await save_events_to_outbox(outbox, job)
        await session.commit()

    async with database() as session:
        rows = await session.execute(
            text("SELECT type_, payload FROM outbox_messages ORDER BY id"),
        )
        records = rows.all()

    assert [record[0] for record in records] == [
        "media.processing.job.created",
        "media.processing.job.started",
        "media.processing.job.succeeded",
    ]
    payload = records[2][1]
    assert payload["job_id"] == str(job.id)
    assert payload["asset_id"] == str(asset.id)
    assert payload["namespace"] == asset.scope.namespace
    assert payload["operation"] == "ocr"
    assert "spec" not in payload
    assert "result" not in payload


async def test_outbox_failure_before_commit_leaves_no_job(
    database: async_sessionmaker[AsyncSession],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    asset = build_ready_asset()
    await persist_asset(database, asset)
    now = datetime.now(UTC)

    job = logic.create_processing_job(
        asset_id=asset.id,
        scope=asset.scope,
        operation="transcribe",
        schema_version=1,
        processor_version="1",
        result_version=1,
        spec={},
        execution={},
        fingerprint="outbox-rollback",
        now=now,
    )

    with pytest.raises(RuntimeError, match="outbox write failed"):
        async with database() as session:
            outbox = SqlAlchemyOutboxStore(session, notify_channel=OUTBOX_CHANNEL)
            outbox.save_all = AsyncMock(side_effect=RuntimeError("outbox write failed"))
            await SqlAlchemyProcessingJobRepository(session).create(job)
            await save_events_to_outbox(outbox, job)
            await session.commit()

    assert await read_processing_job(database, job.id) is None

    async with database() as session:
        assert await count_rows(session, "processing_jobs") == 0
        assert await count_rows(session, "outbox_messages") == 0
