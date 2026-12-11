from __future__ import annotations

import asyncio
from uuid import uuid4

import pytest
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from src.application.inference.commands import reserve_inference_call
from src.application.inference.dtos import ModelRef
from src.application.inference.repositories import InferenceReservation
from src.infra.database.repositories import SqlAlchemyInferenceCallRepository, SqlAlchemyProcessingJobRepository
from tests.integration.conftest import persist_asset
from tests.support.factories.assets import build_ready_asset
from tests.support.factories.processing import make_processing_job

pytestmark = [pytest.mark.integration, pytest.mark.concurrency]

MODEL = ModelRef(provider="openai", id="whisper-1")


async def _persist_job(database: async_sessionmaker[AsyncSession]):
    asset = build_ready_asset()
    await persist_asset(database, asset)
    job = make_processing_job(asset=asset, fingerprint=f"reserve-{uuid4()}")
    async with database() as session:
        await SqlAlchemyProcessingJobRepository(session).create(job)
        await session.commit()
    return job


async def test_concurrent_reserve_inference_call_single_acquisition(
    database: async_sessionmaker[AsyncSession],
) -> None:
    job = await _persist_job(database)
    barrier = asyncio.Barrier(2)
    published: list[object] = []

    async def noop_publish(event: object) -> None:
        published.append(event)

    async def reserve_once() -> InferenceReservation:
        async with database() as session:
            await barrier.wait()
            return await reserve_inference_call(
                job.id,
                "transcribe",
                MODEL,
                repository=SqlAlchemyInferenceCallRepository(session),
                publish_usage=noop_publish,
                uow=session,
                attempt=1,
            )

    first, second = await asyncio.gather(reserve_once(), reserve_once())

    acquired = [reservation for reservation in (first, second) if reservation.acquired]
    assert len(acquired) == 1
    assert first.call.id == second.call.id
    assert len(published) == 1
