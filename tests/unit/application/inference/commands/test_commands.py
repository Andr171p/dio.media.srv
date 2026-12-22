"""Guarantees inference command orchestration with fake repository and usage publishing."""

from __future__ import annotations

from datetime import UTC, datetime
from decimal import Decimal
from uuid import UUID, uuid4

import pytest

from src.application.inference.calls import ABANDONED_FAILURE_CODE, InferenceCall, InferenceStatus
from src.application.inference.commands import (
    abandon_unfinished_inference_calls,
    complete_inference_call,
    fail_inference_call,
    reserve_inference_call,
)
from src.application.inference.dtos import ModelRef
from src.application.inference.events import InferenceUsageUpdated
from src.application.inference.exceptions import InferenceCallConflictError
from src.application.inference.usage import Usage, UsageMetric
from tests.support.fakes.repositories import FakeInferenceCallRepository
from tests.support.fakes.uow import FakeUnitOfWork

NOW = datetime(2026, 7, 1, tzinfo=UTC)
JOB_ID = uuid4()
MODEL = ModelRef(provider="test-provider", id="model-a")
STEP = "recognize"


@pytest.fixture
def published_usage() -> list[InferenceUsageUpdated]:
    return []


@pytest.fixture
def usage_publisher(published_usage: list[InferenceUsageUpdated]):
    async def _publish(event: InferenceUsageUpdated) -> None:
        published_usage.append(event)

    return _publish


@pytest.mark.unit
@pytest.mark.asyncio
async def test_reserve_inference_call_persists_and_publishes_usage(
    usage_publisher,
    published_usage: list[InferenceUsageUpdated],
) -> None:
    repository = FakeInferenceCallRepository()
    uow = FakeUnitOfWork()

    reservation = await reserve_inference_call(
        JOB_ID,
        STEP,
        MODEL,
        repository=repository,
        publish_usage=usage_publisher,
        uow=uow,
        attempt=1,
    )

    assert reservation.acquired is True
    assert reservation.call.status is InferenceStatus.RUNNING
    assert reservation.call.provider == MODEL.provider
    assert uow.commits == 1
    assert len(published_usage) == 1
    assert published_usage[0].call_id == reservation.call.id


@pytest.mark.unit
@pytest.mark.asyncio
async def test_reserve_inference_call_reuses_existing_attempt_without_republishing(
    usage_publisher,
    published_usage: list[InferenceUsageUpdated],
) -> None:
    repository = FakeInferenceCallRepository()
    uow = FakeUnitOfWork()
    first = await reserve_inference_call(
        JOB_ID,
        STEP,
        MODEL,
        repository=repository,
        publish_usage=usage_publisher,
        uow=uow,
    )

    published_usage.clear()
    uow.commits = 0

    second = await reserve_inference_call(
        JOB_ID,
        STEP,
        MODEL,
        repository=repository,
        publish_usage=usage_publisher,
        uow=uow,
    )

    assert second.acquired is False
    assert second.call.id == first.call.id
    assert published_usage == []
    assert uow.commits == 1


@pytest.mark.unit
@pytest.mark.asyncio
async def test_reserve_inference_call_rejects_conflicting_model(usage_publisher) -> None:
    repository = FakeInferenceCallRepository()
    existing = InferenceCall(
        id=uuid4(),
        job_id=JOB_ID,
        step=STEP,
        attempt=1,
        provider="other-provider",
        model="other-model",
        status=InferenceStatus.RUNNING,
        created_at=NOW,
        updated_at=NOW,
    )
    repository.seed(existing)
    uow = FakeUnitOfWork()

    with pytest.raises(InferenceCallConflictError):
        await reserve_inference_call(
            JOB_ID,
            STEP,
            MODEL,
            repository=repository,
            publish_usage=usage_publisher,
            uow=uow,
        )


@pytest.mark.unit
@pytest.mark.asyncio
async def test_complete_inference_call_persists_terminal_state(
    usage_publisher,
    published_usage: list[InferenceUsageUpdated],
) -> None:
    repository = FakeInferenceCallRepository()
    seed = InferenceCall(
        id=uuid4(),
        job_id=JOB_ID,
        step=STEP,
        attempt=1,
        provider=MODEL.provider,
        model=MODEL.id,
        status=InferenceStatus.RUNNING,
        created_at=NOW,
        updated_at=NOW,
    )
    repository.seed(seed)
    uow = FakeUnitOfWork()
    usage = Usage(metrics={UsageMetric.TOTAL_TOKENS: Decimal(3)})

    completed = await complete_inference_call(
        seed.id,
        "results/key",
        usage=usage,
        repository=repository,
        publish_usage=usage_publisher,
        uow=uow,
    )

    assert completed.status is InferenceStatus.SUCCEEDED
    assert completed.result_key == "results/key"
    assert uow.commits == 1
    assert len(published_usage) == 1


@pytest.mark.unit
@pytest.mark.asyncio
async def test_fail_inference_call_persists_failure(usage_publisher) -> None:
    repository = FakeInferenceCallRepository()
    seed = InferenceCall(
        id=uuid4(),
        job_id=JOB_ID,
        step=STEP,
        attempt=1,
        provider=MODEL.provider,
        model=MODEL.id,
        status=InferenceStatus.RUNNING,
        created_at=NOW,
        updated_at=NOW,
    )
    repository.seed(seed)
    uow = FakeUnitOfWork()

    failed = await fail_inference_call(
        seed.id,
        "provider_timeout",
        repository=repository,
        publish_usage=usage_publisher,
        uow=uow,
    )

    assert failed.status is InferenceStatus.FAILED
    assert failed.failure_code == "provider_timeout"
    assert uow.commits == 1


def _call(step: str, status: InferenceStatus, *, job_id: UUID = JOB_ID) -> InferenceCall:
    return InferenceCall(
        id=uuid4(),
        job_id=job_id,
        step=step,
        provider=MODEL.provider,
        model=MODEL.id,
        status=status,
        created_at=NOW,
        updated_at=NOW,
    )


@pytest.mark.unit
@pytest.mark.asyncio
async def test_abandon_unfinished_inference_calls_closes_only_unfinished_calls_of_job(
    usage_publisher,
    published_usage: list[InferenceUsageUpdated],
) -> None:
    repository = FakeInferenceCallRepository()
    running = _call("frame:0", InferenceStatus.RUNNING)
    unknown = _call("frame:1", InferenceStatus.UNKNOWN)
    succeeded = _call("frame:2", InferenceStatus.SUCCEEDED)
    foreign = _call("frame:0", InferenceStatus.RUNNING, job_id=uuid4())
    for call in (running, unknown, succeeded, foreign):
        repository.seed(call)
    uow = FakeUnitOfWork()

    abandoned = await abandon_unfinished_inference_calls(
        JOB_ID,
        repository=repository,
        publish_usage=usage_publisher,
        uow=uow,
    )

    assert {call.id for call in abandoned} == {running.id, unknown.id}
    for call in (running, unknown):
        stored = await repository.get(call.id)
        assert (stored.status, stored.failure_code) == (InferenceStatus.FAILED, ABANDONED_FAILURE_CODE)
    assert await repository.get(succeeded.id) == succeeded
    assert await repository.get(foreign.id) == foreign
    assert {event.call_id for event in published_usage} == {running.id, unknown.id}
    assert uow.commits == 1


@pytest.mark.unit
@pytest.mark.asyncio
async def test_abandon_unfinished_inference_calls_is_idempotent(usage_publisher) -> None:
    repository = FakeInferenceCallRepository()
    repository.seed(_call("frame:0", InferenceStatus.RUNNING))
    uow = FakeUnitOfWork()
    await abandon_unfinished_inference_calls(JOB_ID, repository=repository, publish_usage=usage_publisher, uow=uow)

    again = await abandon_unfinished_inference_calls(
        JOB_ID,
        repository=repository,
        publish_usage=usage_publisher,
        uow=uow,
    )

    assert again == ()
