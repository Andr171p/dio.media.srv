"""Guarantees shared direct-inference executor decisions.

A broken path here means a second paid model call, skipped recovery, or an
InferenceCall created after input validation failed.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from decimal import Decimal
from uuid import uuid4

import pytest
from pydantic import BaseModel

from src.application.inference.calls import InferenceCall, InferenceStatus
from src.application.inference.dtos import InferenceResponse, InferenceTarget, ModelRef, StoredInferenceResponse
from src.application.inference.exceptions import InferenceRecoveryRequiredError
from src.application.inference.execution import execute_direct_inference
from src.application.inference.keys import build_inference_result_key
from src.application.inference.provider_errors import ProviderError, ProviderErrorType
from src.application.inference.recovery import InferenceEnvelopeStore
from src.application.inference.usage import Usage, UsageMetric
from tests.support.fakes.inference import make_inference_scope
from tests.support.fakes.storage import FakeObjectStorage

NOW = datetime(2026, 12, 13, tzinfo=UTC)
JOB_ID = uuid4()
MODEL = ModelRef(provider="test-provider", id="model-a")
SOURCE_KEY = "processing/source.bin"
STEP = "recognize"


class _Result(BaseModel):
    text: str


def _target(*, attempt: int = 1) -> InferenceTarget:
    return InferenceTarget(
        job_id=JOB_ID,
        step=STEP,
        model=MODEL,
        source_key=SOURCE_KEY,
        attempt=attempt,
    )


def _running_call(*, call_id=None, status: InferenceStatus = InferenceStatus.RUNNING) -> InferenceCall:
    return InferenceCall(
        id=call_id or uuid4(),
        job_id=JOB_ID,
        step=STEP,
        attempt=1,
        provider=MODEL.provider,
        model=MODEL.id,
        status=status,
        created_at=NOW,
        updated_at=NOW,
    )


def _response(*, text: str = "ok") -> InferenceResponse[_Result]:
    return InferenceResponse(
        result=_Result(text=text),
        model=MODEL.id,
        usage=Usage(metrics={UsageMetric.TOTAL_TOKENS: Decimal(1)}),
        provider_request_id="req-1",
    )


def _store(storage: FakeObjectStorage) -> InferenceEnvelopeStore[_Result]:
    return InferenceEnvelopeStore[_Result](storage, envelope_type=StoredInferenceResponse[_Result])


def _prepare_tracker(*, fail: Exception | None = None):
    entered = {"count": 0}

    @asynccontextmanager
    async def prepare() -> AsyncIterator[str]:
        entered["count"] += 1
        if fail is not None:
            raise fail
        yield "prepared"

    return prepare, entered


@pytest.mark.unit
@pytest.mark.asyncio
async def test_existing_call_with_checkpoint_skips_prepare_and_invoke() -> None:
    scope, repository, _, _ = make_inference_scope()
    storage = FakeObjectStorage()
    call = _running_call()
    repository.seed(call)

    envelope = StoredInferenceResponse[_Result](
        call_id=call.id,
        job_id=JOB_ID,
        source_key=SOURCE_KEY,
        result=_Result(text="cached"),
        model=MODEL.id,
        provider_request_id="req-1",
    )
    key = build_inference_result_key(JOB_ID, call.id)
    storage.objects[key] = envelope.model_dump_json(by_alias=True).encode("utf-8")

    prepare, prepared = _prepare_tracker()
    invoke_calls: list[str] = []

    async def invoke(prepared_value: str) -> InferenceResponse[_Result]:
        invoke_calls.append(prepared_value)
        return _response()

    result = await execute_direct_inference(
        _target(),
        prepare=prepare,
        execute=invoke,
        envelope_store=_store(storage),
        scope=scope,
    )

    assert result.call_id == call.id
    assert result.object_key == key
    assert prepared["count"] == 0
    assert invoke_calls == []
    stored = await repository.get(call.id)
    assert stored is not None
    assert stored.status is InferenceStatus.SUCCEEDED


@pytest.mark.unit
@pytest.mark.asyncio
async def test_existing_call_without_checkpoint_does_not_start_new_inference() -> None:
    scope, repository, _, _ = make_inference_scope()
    storage = FakeObjectStorage()
    call = _running_call()
    repository.seed(call)

    prepare, prepared = _prepare_tracker()
    invoke_calls: list[str] = []

    async def invoke(prepared_value: str) -> InferenceResponse[_Result]:
        invoke_calls.append(prepared_value)
        return _response()

    with pytest.raises(InferenceRecoveryRequiredError):
        await execute_direct_inference(
            _target(),
            prepare=prepare,
            execute=invoke,
            envelope_store=_store(storage),
            scope=scope,
        )

    assert prepared["count"] == 0
    assert invoke_calls == []
    assert storage.upload_calls == 0


@pytest.mark.unit
@pytest.mark.asyncio
async def test_reservation_race_invokes_only_when_acquired() -> None:
    scope, repository, _, _ = make_inference_scope()
    storage = FakeObjectStorage()
    winner = _running_call()

    envelope = StoredInferenceResponse[_Result](
        call_id=winner.id,
        job_id=JOB_ID,
        source_key=SOURCE_KEY,
        result=_Result(text="winner"),
        model=MODEL.id,
        provider_request_id="req-winner",
    )
    key = build_inference_result_key(JOB_ID, winner.id)
    original = envelope.model_dump_json(by_alias=True).encode("utf-8")
    storage.objects[key] = original

    prepared = {"count": 0}
    invoke_calls: list[str] = []

    @asynccontextmanager
    async def prepare() -> AsyncIterator[str]:
        prepared["count"] += 1
        # Concurrent worker wins the reserve while this worker prepares input.
        repository.seed(winner)
        yield "prepared"

    async def invoke(prepared_value: str) -> InferenceResponse[_Result]:
        invoke_calls.append(prepared_value)
        return _response(text="loser")

    result = await execute_direct_inference(
        _target(),
        prepare=prepare,
        execute=invoke,
        envelope_store=_store(storage),
        scope=scope,
    )

    assert prepared["count"] == 1
    assert invoke_calls == []
    assert result.call_id == winner.id
    assert storage.objects[key] == original


@pytest.mark.unit
@pytest.mark.asyncio
async def test_invalid_input_does_not_create_inference_call() -> None:
    scope, repository, _, _ = make_inference_scope()
    storage = FakeObjectStorage()

    prepare, prepared = _prepare_tracker(fail=ValueError("invalid input"))

    async def invoke(prepared_value: str) -> InferenceResponse[_Result]:
        raise AssertionError("execute must not run after prepare failure")

    with pytest.raises(ValueError, match="invalid input"):
        await execute_direct_inference(
            _target(),
            prepare=prepare,
            execute=invoke,
            envelope_store=_store(storage),
            scope=scope,
        )

    assert prepared["count"] == 1
    assert await repository.list_by_job(JOB_ID) == ()


@pytest.mark.unit
@pytest.mark.asyncio
async def test_provider_rejected_error_fails_call() -> None:
    scope, repository, _, _ = make_inference_scope()
    storage = FakeObjectStorage()
    prepare, _ = _prepare_tracker()

    async def invoke(prepared_value: str) -> InferenceResponse[_Result]:
        raise ProviderError(
            MODEL.provider,
            ProviderErrorType.REJECTED,
            code="bad_request",
            request_id="req-rejected",
        )

    with pytest.raises(ProviderError):
        await execute_direct_inference(
            _target(),
            prepare=prepare,
            execute=invoke,
            envelope_store=_store(storage),
            scope=scope,
        )

    calls = await repository.list_by_job(JOB_ID)
    assert len(calls) == 1
    assert calls[0].status is InferenceStatus.FAILED
    assert calls[0].failure_code == "bad_request"
    assert calls[0].provider_request_id == "req-rejected"


@pytest.mark.unit
@pytest.mark.asyncio
async def test_provider_unknown_error_marks_call_unknown() -> None:
    scope, repository, _, _ = make_inference_scope()
    storage = FakeObjectStorage()
    prepare, _ = _prepare_tracker()

    async def invoke(prepared_value: str) -> InferenceResponse[_Result]:
        raise ProviderError(MODEL.provider, ProviderErrorType.UNKNOWN)

    with pytest.raises(ProviderError):
        await execute_direct_inference(
            _target(),
            prepare=prepare,
            execute=invoke,
            envelope_store=_store(storage),
            scope=scope,
        )

    calls = await repository.list_by_job(JOB_ID)
    assert len(calls) == 1
    assert calls[0].status is InferenceStatus.UNKNOWN


@pytest.mark.unit
@pytest.mark.asyncio
async def test_commit_failure_after_checkpoint_recovers_without_model_call() -> None:
    """Post-commit-failure state: RUNNING call + S3 checkpoint → restore only."""

    scope, repository, _, _ = make_inference_scope()
    storage = FakeObjectStorage()
    call = _running_call()
    repository.seed(call)

    envelope = StoredInferenceResponse[_Result](
        call_id=call.id,
        job_id=JOB_ID,
        source_key=SOURCE_KEY,
        result=_Result(text="already-paid"),
        model=MODEL.id,
        provider_request_id="req-1",
    )
    key = build_inference_result_key(JOB_ID, call.id)
    storage.objects[key] = envelope.model_dump_json(by_alias=True).encode("utf-8")

    prepare, prepared = _prepare_tracker()
    invoke_calls: list[str] = []

    async def invoke(prepared_value: str) -> InferenceResponse[_Result]:
        invoke_calls.append(prepared_value)
        return _response()

    result = await execute_direct_inference(
        _target(),
        prepare=prepare,
        execute=invoke,
        envelope_store=_store(storage),
        scope=scope,
    )

    assert result.object_key == key
    assert prepared["count"] == 0
    assert invoke_calls == []
    stored = await repository.get(call.id)
    assert stored is not None
    assert stored.status is InferenceStatus.SUCCEEDED


@pytest.mark.unit
@pytest.mark.asyncio
async def test_same_attempt_retry_reuses_physical_call() -> None:
    scope, repository, _, _ = make_inference_scope()
    storage = FakeObjectStorage()
    prepare, _ = _prepare_tracker()
    invoke_calls = 0

    async def invoke(prepared_value: str) -> InferenceResponse[_Result]:
        nonlocal invoke_calls
        invoke_calls += 1
        return _response()

    first = await execute_direct_inference(
        _target(),
        prepare=prepare,
        execute=invoke,
        envelope_store=_store(storage),
        scope=scope,
    )
    second = await execute_direct_inference(
        _target(),
        prepare=prepare,
        execute=invoke,
        envelope_store=_store(storage),
        scope=scope,
    )

    assert first.call_id == second.call_id
    assert invoke_calls == 1
    assert len(await repository.list_by_job(JOB_ID)) == 1
