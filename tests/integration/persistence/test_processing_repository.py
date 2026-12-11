from __future__ import annotations

from datetime import UTC, datetime

import pytest
from ddf.application.dtos import OffsetPagination
from ddf.application.exceptions import ConcurrentModificationError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from src.domain.assets import AssetScope
from src.domain.processing import ProcessingStatus
from src.infra.database.repositories import SqlAlchemyProcessingJobRepository
from tests.integration.conftest import persist_asset
from tests.integration.persistence.conftest import read_processing_job
from tests.support.factories.assets import build_asset_scope, build_ready_asset
from tests.support.factories.processing import make_processing_job

pytestmark = pytest.mark.integration


async def test_round_trip_processing_job_all_fields(
    database: async_sessionmaker[AsyncSession],
) -> None:
    now = datetime(2026, 3, 15, 12, 0, tzinfo=UTC)
    asset = build_ready_asset(now=now)
    await persist_asset(database, asset)

    job = make_processing_job(
        asset=asset,
        operation="transcribe",
        status=ProcessingStatus.SUCCEEDED,
        fingerprint="full-round-trip",
        spec={"language": "ru"},
        execution={"profile": "accurate"},
        schema_version=2,
        processor_version="3",
        result_version=2,
        now=now,
    )
    async with database() as session:
        await SqlAlchemyProcessingJobRepository(session).create(job)
        await session.commit()

    loaded = await read_processing_job(database, job.id)
    assert loaded is not None
    assert loaded.id == job.id
    assert loaded.asset_id == asset.id
    assert loaded.scope == asset.scope
    assert loaded.operation == "transcribe"
    assert loaded.schema_version == 2
    assert loaded.spec == {"language": "ru"}
    assert loaded.execution == {"profile": "accurate"}
    assert loaded.fingerprint == "full-round-trip"
    assert loaded.status is ProcessingStatus.SUCCEEDED
    assert loaded.processor_version == "3"
    assert loaded.result_version == 2
    assert loaded.result == {"ok": True}
    assert loaded.artifacts == job.artifacts
    assert loaded.failure is None
    assert loaded.version == 0
    assert loaded.started_at == now
    assert loaded.finished_at == now


async def test_find_reusable_returns_active_job_with_matching_fingerprint(
    database: async_sessionmaker[AsyncSession],
) -> None:
    asset = build_ready_asset()
    await persist_asset(database, asset)

    pending = make_processing_job(asset=asset, fingerprint="reuse-me", status=ProcessingStatus.PENDING)
    failed = make_processing_job(asset=asset, fingerprint="reuse-me", status=ProcessingStatus.FAILED)

    async with database() as session:
        repo = SqlAlchemyProcessingJobRepository(session)
        await repo.create(pending)
        await repo.create(failed)
        await session.commit()

    async with database() as session:
        repo = SqlAlchemyProcessingJobRepository(session)
        reusable = await repo.find_reusable(asset_id=asset.id, fingerprint="reuse-me")

    assert reusable is not None
    assert reusable.id == pending.id
    assert reusable.status is ProcessingStatus.PENDING


async def test_update_bumps_version_and_stale_write_raises(
    database: async_sessionmaker[AsyncSession],
) -> None:
    asset = build_ready_asset()
    await persist_asset(database, asset)
    job = make_processing_job(asset=asset, status=ProcessingStatus.PENDING)

    async with database() as session:
        await SqlAlchemyProcessingJobRepository(session).create(job)
        await session.commit()

    async with database() as session_a, database() as session_b:
        repo_a = SqlAlchemyProcessingJobRepository(session_a)
        repo_b = SqlAlchemyProcessingJobRepository(session_b)

        loaded_a = await repo_a.read(job.id)
        loaded_b = await repo_b.read(job.id)
        assert loaded_a is not None and loaded_b is not None

        now = datetime.now(UTC)
        loaded_a.start(now=now)
        await repo_a.update(loaded_a)
        await session_a.commit()

        assert loaded_a.version == 1

        loaded_b.start(now=now)
        with pytest.raises(ConcurrentModificationError):
            await repo_b.update(loaded_b)


async def test_list_by_asset_respects_scope_isolation(
    database: async_sessionmaker[AsyncSession],
) -> None:
    scope_a = build_asset_scope(namespace="team-a")
    scope_b = build_asset_scope(organization_id=scope_a.organization_id, namespace="team-b")
    asset_a = build_ready_asset(scope=scope_a)
    asset_b = build_ready_asset(scope=scope_b)
    await persist_asset(database, asset_a)
    await persist_asset(database, asset_b)

    job_a = make_processing_job(asset=asset_a, fingerprint="job-a")
    job_b = make_processing_job(asset=asset_b, fingerprint="job-b")

    async with database() as session:
        repo = SqlAlchemyProcessingJobRepository(session)
        await repo.create(job_a)
        await repo.create(job_b)
        await session.commit()

    pagination = OffsetPagination(page=1, size=10)

    async with database() as session:
        repo = SqlAlchemyProcessingJobRepository(session)
        page = await repo.list_by_asset(asset_a.id, scope=scope_a, pagination=pagination)
        wrong_scope = AssetScope(organization_id=scope_a.organization_id, namespace="wrong-ns")
        empty = await repo.list_by_asset(asset_a.id, scope=wrong_scope, pagination=pagination)

    assert [item.id for item in page.items] == [job_a.id]
    assert len(empty.items) == 0


async def test_list_by_asset_does_not_leak_other_assets(
    database: async_sessionmaker[AsyncSession],
) -> None:
    asset_a = build_ready_asset()
    asset_b = build_ready_asset()
    await persist_asset(database, asset_a)
    await persist_asset(database, asset_b)

    job_a = make_processing_job(asset=asset_a, fingerprint="only-a")
    job_b = make_processing_job(asset=asset_b, fingerprint="only-b")

    async with database() as session:
        repo = SqlAlchemyProcessingJobRepository(session)
        await repo.create(job_a)
        await repo.create(job_b)
        await session.commit()

    pagination = OffsetPagination(page=1, size=10)

    async with database() as session:
        repo = SqlAlchemyProcessingJobRepository(session)
        page = await repo.list_by_asset(asset_a.id, scope=asset_a.scope, pagination=pagination)

    assert len(page.items) == 1
    assert page.items[0].id == job_a.id
