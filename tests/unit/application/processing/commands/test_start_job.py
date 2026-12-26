"""Guarantees start_processing_job transitions runnable jobs to RUNNING."""

from __future__ import annotations

import pytest

from src.application.processing.commands import start_processing_job
from src.domain.processing import ProcessingStatus
from tests.support.factories.assets import build_ready_asset
from tests.support.factories.processing import make_processing_job
from tests.support.fakes.outbox import FakeOutboxStore
from tests.support.fakes.repositories import FakeAssetRepository, FakeProcessingJobRepository
from tests.support.fakes.uow import FakeUnitOfWork


@pytest.mark.unit
@pytest.mark.asyncio
async def test_start_processing_job_from_pending() -> None:
    asset = build_ready_asset()
    job = make_processing_job(asset=asset, status=ProcessingStatus.PENDING)
    asset_repo = FakeAssetRepository([asset])
    job_repo = FakeProcessingJobRepository([job])
    outbox = FakeOutboxStore()
    uow = FakeUnitOfWork()

    updated = await start_processing_job(
        job.id,
        asset_repository=asset_repo,
        job_repository=job_repo,
        outbox=outbox,
        uow=uow,
    )

    assert updated.status is ProcessingStatus.RUNNING
    assert updated.started_at is not None
    assert outbox.event_types == ["media.processing.job.started"]
    payload = outbox.messages[0].payload
    assert isinstance(payload, dict)
    assert payload["job_id"] == str(job.id)
    assert payload["asset_id"] == str(job.asset_id)
    assert payload["namespace"] == job.scope.namespace
    assert payload["operation"] == job.operation
    assert uow.commits == 1


@pytest.mark.unit
@pytest.mark.asyncio
async def test_start_processing_job_idempotent_when_already_running() -> None:
    asset = build_ready_asset()
    job = make_processing_job(asset=asset, status=ProcessingStatus.RUNNING)
    started_at = job.started_at
    asset_repo = FakeAssetRepository([asset])
    job_repo = FakeProcessingJobRepository([job])
    outbox = FakeOutboxStore()
    uow = FakeUnitOfWork()

    updated = await start_processing_job(
        job.id,
        asset_repository=asset_repo,
        job_repository=job_repo,
        outbox=outbox,
        uow=uow,
    )

    assert updated.status is ProcessingStatus.RUNNING
    assert updated.started_at == started_at
    assert outbox.messages == []
