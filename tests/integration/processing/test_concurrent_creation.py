from __future__ import annotations

import asyncio
from uuid import UUID

import pytest
from ddf.application.outbox import OutboxStore
from ddf.infra.outbox.sqlalchemy import SqlAlchemyOutboxStore
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from src.application.processing.commands import create_processing_job
from src.application.processing.dtos import CreateProcessingJobDTO
from src.domain.processing import ProcessingJob
from src.infra.database.repositories import SqlAlchemyAssetRepository, SqlAlchemyProcessingJobRepository
from src.infra.outbox import OUTBOX_CHANNEL
from tests.support.factories.auth import build_auth_user

pytestmark = [pytest.mark.integration, pytest.mark.concurrency]


async def _count_active_jobs(database: async_sessionmaker[AsyncSession], asset_id: UUID) -> int:
    async with database() as session:
        result = await session.execute(
            text(
                "SELECT COUNT(*) FROM processing_jobs "
                "WHERE asset_id = :asset_id AND deleted_at IS NULL "
                "AND status NOT IN ('failed', 'cancelled')",
            ),
            {"asset_id": asset_id},
        )
        return int(result.scalar_one())


async def test_concurrent_create_processing_job_single_active_row(
    database: async_sessionmaker[AsyncSession],
    seed_ready_asset,
    test_operation: str,
    processing_config,
) -> None:
    asset = seed_ready_asset
    auth = build_auth_user(
        user_id=asset.created_by,
        organization_id=asset.scope.organization_id,
    )
    scope = asset.scope
    dto = CreateProcessingJobDTO(operation=test_operation, params={"tag": "race"})
    barrier = asyncio.Barrier(2)

    async def create_once() -> ProcessingJob | BaseException:
        try:
            async with database() as session:
                await barrier.wait()
                outbox: OutboxStore = SqlAlchemyOutboxStore(session, notify_channel=OUTBOX_CHANNEL)
                return await create_processing_job(
                    auth,
                    asset.id,
                    dto,
                    scope,
                    config=processing_config,
                    asset_repository=SqlAlchemyAssetRepository(session),
                    job_repository=SqlAlchemyProcessingJobRepository(session),
                    outbox=outbox,
                    uow=session,
                )
        except BaseException as exc:
            return exc

    first, second = await asyncio.gather(create_once(), create_once())

    outcomes = [first, second]
    jobs = [outcome for outcome in outcomes if isinstance(outcome, ProcessingJob)]
    errors = [outcome for outcome in outcomes if isinstance(outcome, BaseException)]

    assert not errors, errors
    assert len(jobs) == 2
    assert jobs[0].id == jobs[1].id
    assert await _count_active_jobs(database, asset.id) == 1
