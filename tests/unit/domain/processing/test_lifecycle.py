"""Guarantees valid ProcessingJob status transitions and idempotent no-ops."""

from __future__ import annotations

import pytest

from src.domain.processing import ProcessingStatus
from src.domain.processing.exceptions import (
    InvalidProcessingStateError,
    ProcessingResultConflictError,
)
from src.domain.processing.vo import ProcessingFailure
from tests.support.factories.processing import NOW, make_asset_ref, make_processing_job


@pytest.mark.unit
def test_pending_start_becomes_running_with_started_at() -> None:
    # Arrange
    job = make_processing_job(status=ProcessingStatus.PENDING)

    # Act
    changed = job.start(now=NOW)

    # Assert
    assert changed is True
    assert job.status is ProcessingStatus.RUNNING
    assert job.started_at == NOW


@pytest.mark.unit
def test_running_start_is_no_op() -> None:
    job = make_processing_job(status=ProcessingStatus.RUNNING)

    changed = job.start(now=NOW)

    assert changed is False
    assert job.status is ProcessingStatus.RUNNING


@pytest.mark.unit
def test_running_complete_becomes_succeeded() -> None:
    job = make_processing_job(status=ProcessingStatus.RUNNING)
    result = {"value": 1}
    artifacts = (make_asset_ref(),)

    changed = job.complete(result=result, artifacts=artifacts, now=NOW)

    assert changed is True
    assert job.status is ProcessingStatus.SUCCEEDED
    assert job.result == result
    assert job.artifacts == artifacts
    assert job.finished_at == NOW


@pytest.mark.unit
def test_succeeded_complete_same_payload_is_no_op() -> None:
    job = make_processing_job(status=ProcessingStatus.SUCCEEDED)
    result = {"ok": True}
    artifacts = job.artifacts

    changed = job.complete(result=result, artifacts=artifacts, now=NOW)

    assert changed is False


@pytest.mark.unit
def test_succeeded_complete_different_payload_raises_conflict() -> None:
    job = make_processing_job(status=ProcessingStatus.SUCCEEDED)

    with pytest.raises(ProcessingResultConflictError):
        job.complete(result={"different": True}, artifacts=job.artifacts, now=NOW)


@pytest.mark.unit
def test_pending_fail_raises_invalid_state() -> None:
    job = make_processing_job(status=ProcessingStatus.PENDING)

    with pytest.raises(InvalidProcessingStateError):
        job.fail(failure=ProcessingFailure(code="x"), now=NOW)


@pytest.mark.unit
def test_running_fail_becomes_failed() -> None:
    job = make_processing_job(status=ProcessingStatus.RUNNING)
    failure = ProcessingFailure(code="provider_error")

    changed = job.fail(failure=failure, now=NOW)

    assert changed is True
    assert job.status is ProcessingStatus.FAILED
    assert job.failure == failure


@pytest.mark.unit
def test_succeeded_fail_raises_invalid_state() -> None:
    job = make_processing_job(status=ProcessingStatus.SUCCEEDED)

    with pytest.raises(InvalidProcessingStateError):
        job.fail(failure=ProcessingFailure(code="late"), now=NOW)


@pytest.mark.unit
def test_failed_fail_is_no_op() -> None:
    job = make_processing_job(status=ProcessingStatus.FAILED)

    changed = job.fail(failure=ProcessingFailure(code="again"), now=NOW)

    assert changed is False


@pytest.mark.unit
def test_pending_cancel_becomes_cancelled() -> None:
    job = make_processing_job(status=ProcessingStatus.PENDING)

    changed = job.request_cancellation(now=NOW)

    assert changed is True
    assert job.status is ProcessingStatus.CANCELLED
    assert job.cancellation_requested_at == NOW


@pytest.mark.unit
def test_running_cancel_becomes_cancelling() -> None:
    job = make_processing_job(status=ProcessingStatus.RUNNING)

    changed = job.request_cancellation(now=NOW)

    assert changed is True
    assert job.status is ProcessingStatus.CANCELLING


@pytest.mark.unit
def test_cancelling_cancel_is_no_op() -> None:
    job = make_processing_job(status=ProcessingStatus.CANCELLING)

    changed = job.request_cancellation(now=NOW)

    assert changed is False


@pytest.mark.unit
def test_cancelling_confirm_becomes_cancelled() -> None:
    job = make_processing_job(status=ProcessingStatus.CANCELLING)

    changed = job.confirm_cancellation(now=NOW)

    assert changed is True
    assert job.status is ProcessingStatus.CANCELLED


@pytest.mark.unit
def test_running_confirm_raises_invalid_state() -> None:
    job = make_processing_job(status=ProcessingStatus.RUNNING)

    with pytest.raises(InvalidProcessingStateError):
        job.confirm_cancellation(now=NOW)


@pytest.mark.unit
def test_cancelling_complete_raises_invalid_state() -> None:
    job = make_processing_job(status=ProcessingStatus.CANCELLING)

    with pytest.raises(InvalidProcessingStateError):
        job.complete(result={"x": 1}, artifacts=(make_asset_ref(),), now=NOW)


@pytest.mark.unit
def test_cancelled_complete_raises_invalid_state() -> None:
    job = make_processing_job(status=ProcessingStatus.CANCELLED)

    with pytest.raises(InvalidProcessingStateError):
        job.complete(result={"x": 1}, artifacts=(make_asset_ref(),), now=NOW)


@pytest.mark.unit
def test_failed_start_raises_invalid_state() -> None:
    job = make_processing_job(status=ProcessingStatus.FAILED)

    with pytest.raises(InvalidProcessingStateError):
        job.start(now=NOW)
