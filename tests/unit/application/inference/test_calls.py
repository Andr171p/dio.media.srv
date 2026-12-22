"""Guarantees inference call lifecycle transitions and idempotent fact merging."""

from __future__ import annotations

from dataclasses import replace
from datetime import UTC, datetime
from decimal import Decimal
from uuid import uuid4

import pytest

from src.application.inference.calls import (
    ABANDONED_FAILURE_CODE,
    InferenceCall,
    InferenceStatus,
    abandon_call,
    attach_provider_request,
    complete_call,
    fail_call,
    mark_call_unknown,
)
from src.application.inference.exceptions import InferenceCallConflictError, InvalidInferenceStateError
from src.application.inference.usage import Usage, UsageMetric

NOW = datetime(2026, 1, 2, tzinfo=UTC)
LATER = datetime(2026, 1, 3, tzinfo=UTC)


def _running_call(*, status: InferenceStatus = InferenceStatus.RUNNING) -> InferenceCall:
    return InferenceCall(
        id=uuid4(),
        created_at=NOW,
        updated_at=NOW,
        job_id=uuid4(),
        step="recognize",
        provider="test",
        model="model-a",
        status=status,
    )


@pytest.mark.unit
def test_attach_provider_request_sets_id_and_promotes_unknown_to_running() -> None:
    call = _running_call(status=InferenceStatus.UNKNOWN)

    updated = attach_provider_request(call, "req-1", now=NOW)

    assert updated.provider_request_id == "req-1"
    assert updated.status is InferenceStatus.RUNNING
    assert updated.revision == call.revision + 1


@pytest.mark.unit
def test_attach_provider_request_idempotent_when_same_id() -> None:
    call = attach_provider_request(_running_call(), "req-1", now=NOW)

    again = attach_provider_request(call, "req-1", now=NOW)

    assert again == call


@pytest.mark.unit
def test_attach_provider_request_conflicting_id_raises() -> None:
    call = attach_provider_request(_running_call(), "req-1", now=NOW)

    with pytest.raises(InferenceCallConflictError):
        attach_provider_request(call, "req-2", now=NOW)


@pytest.mark.unit
def test_complete_call_succeeds_and_is_idempotent() -> None:
    call = _running_call()
    usage = Usage(metrics={UsageMetric.TOTAL_TOKENS: Decimal(10)})

    completed = complete_call(call, result_key="s3/key", usage=usage, now=NOW)

    assert completed.status is InferenceStatus.SUCCEEDED
    assert completed.result_key == "s3/key"
    assert completed.finished_at == NOW

    again = complete_call(completed, result_key="s3/key", now=NOW)
    assert again == completed


@pytest.mark.unit
def test_complete_call_from_failed_raises() -> None:
    failed = fail_call(_running_call(), now=NOW, failure_code="err")

    with pytest.raises(InvalidInferenceStateError):
        complete_call(failed, result_key="key", now=NOW)


@pytest.mark.unit
def test_fail_call_succeeds_and_blocks_complete() -> None:
    call = _running_call()

    failed = fail_call(call, now=NOW, failure_code="timeout")

    assert failed.status is InferenceStatus.FAILED
    assert failed.failure_code == "timeout"


@pytest.mark.unit
def test_fail_call_from_succeeded_raises() -> None:
    succeeded = complete_call(_running_call(), result_key="k", now=NOW)

    with pytest.raises(InvalidInferenceStateError):
        fail_call(succeeded, now=NOW, failure_code="late")


@pytest.mark.unit
def test_mark_call_unknown_from_running() -> None:
    call = _running_call()

    updated = mark_call_unknown(call, now=NOW)

    assert updated.status is InferenceStatus.UNKNOWN


@pytest.mark.unit
def test_mark_call_unknown_terminal_is_no_op() -> None:
    terminal = complete_call(_running_call(), result_key="k", now=NOW)

    assert mark_call_unknown(terminal, now=NOW) == terminal


@pytest.mark.unit
@pytest.mark.parametrize("status", [InferenceStatus.RUNNING, InferenceStatus.UNKNOWN])
def test_abandon_call_fails_unfinished_call_keeping_provider_facts(status: InferenceStatus) -> None:
    usage = Usage(metrics={UsageMetric.TOTAL_TOKENS: Decimal(7)})
    call = replace(_running_call(status=status), provider_request_id="req-1", usage=usage)

    abandoned = abandon_call(call, now=LATER)

    assert abandoned.status is InferenceStatus.FAILED
    assert abandoned.failure_code == ABANDONED_FAILURE_CODE
    assert abandoned.finished_at == LATER
    assert (abandoned.provider_request_id, abandoned.usage) == ("req-1", usage)
    assert abandoned.revision == call.revision + 1


@pytest.mark.unit
@pytest.mark.parametrize(
    "terminal",
    [
        complete_call(_running_call(), result_key="k", now=NOW),
        fail_call(_running_call(), now=NOW, failure_code="rejected"),
    ],
    ids=["succeeded", "failed"],
)
def test_abandon_call_keeps_terminal_call(terminal: InferenceCall) -> None:
    assert abandon_call(terminal, now=LATER) == terminal
