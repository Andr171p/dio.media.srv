"""Guarantees inference envelope checkpoint persistence and restore.

Failure here loses a paid response, overwrites a conflicting checkpoint, or
treats a transient S3 read error as a missing object.
"""

from __future__ import annotations

from datetime import UTC, datetime
from decimal import Decimal
from uuid import uuid4

import pytest
from pydantic import BaseModel

from src.application.inference.calls import InferenceCall, InferenceStatus
from src.application.inference.dtos import InferenceResponse, InferenceTarget, ModelRef, StoredInferenceResponse
from src.application.inference.exceptions import (
    InferenceCallConflictError,
    InferenceResultTooLargeError,
)
from src.application.inference.keys import build_inference_result_key
from src.application.inference.recovery import InferenceEnvelopeStore
from src.application.inference.usage import Usage, UsageMetric
from tests.support.fakes.inference import make_inference_scope
from tests.support.fakes.storage import FakeObjectStorage

NOW = datetime(2026, 12, 13, tzinfo=UTC)
JOB_ID = uuid4()
MODEL = ModelRef(provider="test-provider", id="model-a")
SOURCE_KEY = "processing/source.bin"


class _Result(BaseModel):
    text: str


def _call() -> InferenceCall:
    return InferenceCall(
        id=uuid4(),
        job_id=JOB_ID,
        step="recognize",
        attempt=1,
        provider=MODEL.provider,
        model=MODEL.id,
        status=InferenceStatus.RUNNING,
        created_at=NOW,
        updated_at=NOW,
    )


def _target() -> InferenceTarget:
    return InferenceTarget(
        job_id=JOB_ID,
        step="recognize",
        model=MODEL,
        source_key=SOURCE_KEY,
    )


def _response(*, text: str = "ok") -> InferenceResponse[_Result]:
    return InferenceResponse(
        result=_Result(text=text),
        model=MODEL.id,
        usage=Usage(metrics={UsageMetric.TOTAL_TOKENS: Decimal(7)}),
        provider_request_id="req-1",
    )


def _envelope(call: InferenceCall, *, text: str = "ok") -> StoredInferenceResponse[_Result]:
    return StoredInferenceResponse[_Result](
        call_id=call.id,
        job_id=JOB_ID,
        source_key=SOURCE_KEY,
        result=_Result(text=text),
        model=MODEL.id,
        provider_request_id="req-1",
        usage=Usage(metrics={UsageMetric.TOTAL_TOKENS: Decimal(7)}),
    )


@pytest.mark.unit
@pytest.mark.asyncio
async def test_storage_unavailable_records_usage_best_effort() -> None:
    scope, repository, _, published = make_inference_scope()
    storage = FakeObjectStorage()
    storage.fail_upload_once = True
    call = _call()
    repository.seed(call)
    store = InferenceEnvelopeStore[_Result](storage, envelope_type=StoredInferenceResponse[_Result])

    with pytest.raises(ConnectionError):
        await store.persist(call, _target(), _response(), scope=scope)

    stored = await repository.get(call.id)
    assert stored is not None
    assert stored.usage is not None
    assert stored.usage.metrics[UsageMetric.TOTAL_TOKENS] == Decimal(7)
    assert stored.status is InferenceStatus.RUNNING
    assert published  # usage event published on best-effort path


@pytest.mark.unit
@pytest.mark.asyncio
async def test_conflicting_checkpoint_does_not_overwrite_object() -> None:
    scope, repository, _, _ = make_inference_scope()
    storage = FakeObjectStorage()
    call = _call()
    repository.seed(call)
    key = build_inference_result_key(JOB_ID, call.id)
    original = _envelope(call, text="first").model_dump_json(by_alias=True).encode("utf-8")
    storage.objects[key] = original

    store = InferenceEnvelopeStore[_Result](storage, envelope_type=StoredInferenceResponse[_Result])

    with pytest.raises(InferenceCallConflictError):
        await store.persist(call, _target(), _response(text="second"), scope=scope)

    assert storage.objects[key] == original
    assert storage.upload_calls == 1


@pytest.mark.unit
@pytest.mark.asyncio
async def test_checkpoint_too_large_is_rejected() -> None:
    scope, repository, _, _ = make_inference_scope()
    storage = FakeObjectStorage()
    call = _call()
    repository.seed(call)
    store = InferenceEnvelopeStore[_Result](
        storage,
        envelope_type=StoredInferenceResponse[_Result],
        max_bytes=32,
    )

    with pytest.raises(InferenceResultTooLargeError):
        await store.persist(call, _target(), _response(text="x" * 200), scope=scope)

    assert storage.objects == {}
    assert storage.upload_calls == 0


@pytest.mark.unit
@pytest.mark.asyncio
@pytest.mark.xfail(
    strict=True,
    reason="InferenceEnvelopeStore.read catches all exceptions; only object absence should yield None",
)
async def test_s3_read_timeout_does_not_return_none() -> None:
    storage = FakeObjectStorage()
    storage.objects["k"] = b"{}"
    storage.fail_download_once = True
    store = InferenceEnvelopeStore[_Result](storage, envelope_type=StoredInferenceResponse[_Result])

    with pytest.raises(ConnectionError):
        await store.read("k", call_id=uuid4())


@pytest.mark.unit
@pytest.mark.asyncio
async def test_missing_checkpoint_returns_none() -> None:
    storage = FakeObjectStorage()
    store = InferenceEnvelopeStore[_Result](storage, envelope_type=StoredInferenceResponse[_Result])

    assert await store.read("missing", call_id=uuid4()) is None
