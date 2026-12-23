"""Guarantees inference tracking state transitions for provider errors.

Wrong mapping leaves RUNNING calls after a definitive reject or fails a call
that should stay recoverable as UNKNOWN.
"""

from __future__ import annotations

from datetime import UTC, datetime
from uuid import uuid4

import pytest

from src.application.inference.calls import InferenceCall, InferenceStatus
from src.application.inference.dtos import InferenceTarget, ModelRef
from src.application.inference.exceptions import InferenceCallConflictError
from src.application.inference.provider_errors import ProviderError, ProviderErrorType
from src.application.inference.tracking import (
    handle_operation_error,
    handle_submission_error,
    validate_call,
)
from tests.support.fakes.inference import make_inference_scope

NOW = datetime(2026, 12, 13, tzinfo=UTC)
JOB_ID = uuid4()
MODEL = ModelRef(provider="test-provider", id="model-a")


def _call(**overrides: object) -> InferenceCall:
    values: dict[str, object] = {
        "id": uuid4(),
        "job_id": JOB_ID,
        "step": "recognize",
        "attempt": 1,
        "provider": MODEL.provider,
        "model": MODEL.id,
        "status": InferenceStatus.RUNNING,
        "created_at": NOW,
        "updated_at": NOW,
    }
    values.update(overrides)
    return InferenceCall(**values)  # type: ignore[arg-type]


def _target(**overrides: object) -> InferenceTarget:
    values: dict[str, object] = {
        "job_id": JOB_ID,
        "step": "recognize",
        "model": MODEL,
        "source_key": "source.bin",
        "attempt": 1,
    }
    values.update(overrides)
    return InferenceTarget(**values)  # type: ignore[arg-type]


@pytest.mark.unit
def test_validate_call_rejects_model_mismatch() -> None:
    call = _call(provider="other", model="other-model")

    with pytest.raises(InferenceCallConflictError):
        validate_call(call, _target())


@pytest.mark.unit
@pytest.mark.asyncio
async def test_handle_submission_error_fails_on_operation_failed() -> None:
    scope, repository, _, _ = make_inference_scope()
    call = _call()
    repository.seed(call)

    await handle_submission_error(
        call,
        ProviderError(MODEL.provider, ProviderErrorType.OPERATION_FAILED, code="op_failed"),
        direct=True,
        scope=scope,
    )

    stored = await repository.get(call.id)
    assert stored is not None
    assert stored.status is InferenceStatus.FAILED
    assert stored.failure_code == "op_failed"


@pytest.mark.unit
@pytest.mark.asyncio
async def test_handle_submission_error_fails_on_unavailable_rate_limit() -> None:
    scope, repository, _, _ = make_inference_scope()
    call = _call()
    repository.seed(call)

    await handle_submission_error(
        call,
        ProviderError(MODEL.provider, ProviderErrorType.UNAVAILABLE, code="rate_limited"),
        direct=True,
        scope=scope,
    )

    stored = await repository.get(call.id)
    assert stored is not None
    assert stored.status is InferenceStatus.FAILED
    assert stored.failure_code == "rate_limited"


@pytest.mark.unit
@pytest.mark.asyncio
async def test_handle_operation_error_ignores_non_failed_types() -> None:
    scope, repository, _, _ = make_inference_scope()
    call = _call()
    repository.seed(call)

    await handle_operation_error(
        call,
        ProviderError(MODEL.provider, ProviderErrorType.UNAVAILABLE),
        scope=scope,
    )

    stored = await repository.get(call.id)
    assert stored is not None
    assert stored.status is InferenceStatus.RUNNING


@pytest.mark.unit
@pytest.mark.asyncio
async def test_handle_operation_error_fails_call() -> None:
    scope, repository, _, _ = make_inference_scope()
    call = _call()
    repository.seed(call)

    await handle_operation_error(
        call,
        ProviderError(MODEL.provider, ProviderErrorType.OPERATION_FAILED, code="gone"),
        scope=scope,
    )

    stored = await repository.get(call.id)
    assert stored is not None
    assert stored.status is InferenceStatus.FAILED
    assert stored.failure_code == "gone"
