"""Guarantees cancel_processing_job requests cancellation and emits domain events."""

from __future__ import annotations

import pytest

from src.application.processing.commands import (
    cancel_processing_job,
    confirm_processing_cancellation,
    fail_processing_job,
)
from src.domain.processing import ProcessingStatus
from tests.support.factories.processing import make_processing_job
from tests.support.fakes.outbox import FakeOutboxStore
from tests.support.fakes.repositories import FakeProcessingJobRepository
from tests.support.fakes.uow import FakeUnitOfWork


@pytest.mark.unit
@pytest.mark.asyncio
async def test_cancel_processing_job_from_running() -> None:
    job = make_processing_job(status=ProcessingStatus.RUNNING)
    job_repo = FakeProcessingJobRepository([job])
    outbox = FakeOutboxStore()
    uow = FakeUnitOfWork()

    updated = await cancel_processing_job(
        job.id,
        job_repository=job_repo,
        outbox=outbox,
        uow=uow,
    )

    assert updated.status is ProcessingStatus.CANCELLING
    assert "media.processing.job.cancellation_requested" in outbox.event_types
    assert uow.commits == 1


@pytest.mark.unit
@pytest.mark.asyncio
async def test_cancel_processing_job_from_pending_is_terminal_cancelled() -> None:
    job = make_processing_job(status=ProcessingStatus.PENDING)
    job_repo = FakeProcessingJobRepository([job])
    outbox = FakeOutboxStore()
    uow = FakeUnitOfWork()

    updated = await cancel_processing_job(
        job.id,
        job_repository=job_repo,
        outbox=outbox,
        uow=uow,
    )

    assert updated.status is ProcessingStatus.CANCELLED
    assert "media.processing.job.cancelled" in outbox.event_types
    cancelled = next(message for message in outbox.messages if message.type == "media.processing.job.cancelled")
    assert isinstance(cancelled.payload, dict)
    assert cancelled.payload["asset_id"] == str(job.asset_id)
    assert cancelled.payload["namespace"] == job.scope.namespace
    assert cancelled.payload["operation"] == job.operation


@pytest.mark.unit
@pytest.mark.asyncio
async def test_fail_processing_job_does_not_fail_job_while_cancelling() -> None:
    job = make_processing_job(status=ProcessingStatus.CANCELLING)
    job_repo = FakeProcessingJobRepository([job])
    outbox = FakeOutboxStore()
    uow = FakeUnitOfWork()

    updated = await fail_processing_job(
        job.id,
        "worker_error",
        job_repository=job_repo,
        outbox=outbox,
        uow=uow,
    )

    assert updated.status is ProcessingStatus.CANCELLING
    assert outbox.messages == []
    assert uow.commits == 0


@pytest.mark.unit
@pytest.mark.asyncio
async def test_fail_processing_job_writes_failed_event_with_failure_code() -> None:
    job = make_processing_job(status=ProcessingStatus.RUNNING)
    job_repo = FakeProcessingJobRepository([job])
    outbox = FakeOutboxStore()
    uow = FakeUnitOfWork()

    updated = await fail_processing_job(
        job.id,
        "worker_error",
        job_repository=job_repo,
        outbox=outbox,
        uow=uow,
    )

    assert updated.status is ProcessingStatus.FAILED
    assert outbox.event_types == ["media.processing.job.failed"]
    failed = outbox.messages[0]
    assert isinstance(failed.payload, dict)
    assert failed.payload["job_id"] == str(job.id)
    assert failed.payload["asset_id"] == str(job.asset_id)
    assert failed.payload["namespace"] == job.scope.namespace
    assert failed.payload["operation"] == job.operation
    assert failed.payload["failure_code"] == "worker_error"
    assert uow.commits == 1


@pytest.mark.unit
@pytest.mark.asyncio
@pytest.mark.parametrize("status", [ProcessingStatus.SUCCEEDED, ProcessingStatus.CANCELLED])
async def test_confirm_processing_cancellation_is_noop_for_terminal_jobs(status: ProcessingStatus) -> None:
    job = make_processing_job(status=status)
    job_repo = FakeProcessingJobRepository([job])
    outbox = FakeOutboxStore()
    uow = FakeUnitOfWork()

    updated = await confirm_processing_cancellation(
        job.id,
        job_repository=job_repo,
        outbox=outbox,
        uow=uow,
    )

    assert updated.status is status
    assert outbox.messages == []
    assert uow.commits == 0
