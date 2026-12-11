"""Guarantees cancellation requests and confirmation respect terminal and in-flight states."""

from __future__ import annotations

import pytest

from src.domain.processing import ProcessingStatus
from src.domain.processing.exceptions import InvalidProcessingStateError
from tests.support.factories.processing import NOW, make_processing_job


@pytest.mark.unit
@pytest.mark.parametrize(
    "status",
    [
        ProcessingStatus.SUCCEEDED,
        ProcessingStatus.FAILED,
        ProcessingStatus.CANCELLED,
    ],
)
def test_cancel_from_terminal_status_is_no_op(status: ProcessingStatus) -> None:
    job = make_processing_job(status=status)

    changed = job.request_cancellation(now=NOW)

    assert changed is False
    assert job.status is status


@pytest.mark.unit
def test_confirm_only_from_cancelling() -> None:
    for status in (ProcessingStatus.PENDING, ProcessingStatus.RUNNING, ProcessingStatus.SUCCEEDED):
        job = make_processing_job(status=status)

        with pytest.raises(InvalidProcessingStateError):
            job.confirm_cancellation(now=NOW)


@pytest.mark.unit
def test_confirm_from_cancelled_is_no_op() -> None:
    job = make_processing_job(status=ProcessingStatus.CANCELLED)

    changed = job.confirm_cancellation(now=NOW)

    assert changed is False


@pytest.mark.unit
def test_cancel_race_pending_vs_running_paths() -> None:
    pending_job = make_processing_job(status=ProcessingStatus.PENDING)
    running_job = make_processing_job(status=ProcessingStatus.RUNNING)

    assert pending_job.request_cancellation(now=NOW) is True
    assert pending_job.status is ProcessingStatus.CANCELLED

    assert running_job.request_cancellation(now=NOW) is True
    assert running_job.status is ProcessingStatus.CANCELLING
    assert running_job.confirm_cancellation(now=NOW) is True
    assert running_job.status is ProcessingStatus.CANCELLED
