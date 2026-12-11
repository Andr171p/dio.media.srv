from __future__ import annotations

from dataclasses import replace
from datetime import UTC, datetime
from decimal import Decimal
from uuid import uuid4

import pytest
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from src.application.inference.calls import InferenceCall, InferenceStatus
from src.application.inference.usage import ReportedCharge, Usage
from src.infra.database.repositories import SqlAlchemyInferenceCallRepository, SqlAlchemyProcessingJobRepository
from tests.integration.conftest import persist_asset
from tests.support.factories.assets import build_ready_asset
from tests.support.factories.processing import make_processing_job

pytestmark = pytest.mark.integration


async def _persist_job(database: async_sessionmaker[AsyncSession]) -> tuple[object, object]:
    asset = build_ready_asset()
    await persist_asset(database, asset)
    job = make_processing_job(asset=asset, fingerprint=f"inference-{uuid4()}")
    async with database() as session:
        await SqlAlchemyProcessingJobRepository(session).create(job)
        await session.commit()
    return asset, job


def _running_call(*, job_id, step: str = "transcribe", attempt: int = 1) -> InferenceCall:
    now = datetime.now(UTC)
    return InferenceCall(
        id=uuid4(),
        job_id=job_id,
        step=step,
        attempt=attempt,
        provider="openai",
        model="whisper-1",
        status=InferenceStatus.RUNNING,
        created_at=now,
        updated_at=now,
    )


async def test_round_trip_inference_call_with_decimal_usage(
    database: async_sessionmaker[AsyncSession],
) -> None:
    _, job = await _persist_job(database)
    usage = Usage(
        metrics={
            "input_tokens": Decimal("123.4500"),
            "audio_seconds": Decimal("45.5"),
        },
        reported_charge=ReportedCharge(amount=Decimal("0.0199"), currency="USD"),
    )

    call = replace(
        _running_call(job_id=job.id),
        usage=usage,
        provider_request_id="req-abc",
        result_key="results/key.json",
        actual_model="whisper-1",
        finished_at=datetime.now(UTC),
        status=InferenceStatus.SUCCEEDED,
    )

    async with database() as session:
        repo = SqlAlchemyInferenceCallRepository(session)
        reservation = await repo.reserve(call)
        await session.commit()
        assert reservation.acquired is True

    async with database() as session:
        loaded = await SqlAlchemyInferenceCallRepository(session).get(call.id)

    assert loaded is not None
    assert loaded.job_id == job.id
    assert loaded.step == "transcribe"
    assert loaded.attempt == 1
    assert loaded.provider == "openai"
    assert loaded.model == "whisper-1"
    assert loaded.status is InferenceStatus.SUCCEEDED
    assert loaded.provider_request_id == "req-abc"
    assert loaded.result_key == "results/key.json"
    assert loaded.actual_model == "whisper-1"
    assert loaded.usage is not None
    assert loaded.usage.metrics["input_tokens"] == Decimal("123.4500")
    assert loaded.usage.metrics["audio_seconds"] == Decimal("45.5")
    assert loaded.usage.reported_charge is not None
    assert loaded.usage.reported_charge.amount == Decimal("0.0199")
    assert loaded.usage.reported_charge.currency == "USD"


async def test_reserve_second_attempt_returns_existing_without_acquiring(
    database: async_sessionmaker[AsyncSession],
) -> None:
    _, job = await _persist_job(database)
    first = _running_call(job_id=job.id)
    second = replace(_running_call(job_id=job.id), id=uuid4(), model="gpt-4o")

    async with database() as session:
        repo = SqlAlchemyInferenceCallRepository(session)
        first_reservation = await repo.reserve(first)
        await session.commit()

    async with database() as session:
        repo = SqlAlchemyInferenceCallRepository(session)
        second_reservation = await repo.reserve(second)
        await session.commit()

    assert first_reservation.acquired is True
    assert second_reservation.acquired is False
    assert second_reservation.call.id == first.id
    assert second_reservation.call.model == "whisper-1"
