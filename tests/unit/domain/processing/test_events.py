"""Guarantees domain events are emitted once per meaningful lifecycle change."""

from __future__ import annotations

from uuid import uuid4

import pytest

from src.domain.assets import AssetScope
from src.domain.processing import ProcessingStatus, logic
from src.domain.processing.events import (
    ProcessingJobCancellationRequested,
    ProcessingJobCreated,
    ProcessingJobFailed,
    ProcessingJobSucceeded,
)
from src.domain.processing.vo import ProcessingFailure
from tests.support.factories.processing import NOW, make_asset_ref, make_processing_job


def _event_types(job) -> list[type]:
    return [type(event) for event in job.collect_events()]


@pytest.mark.unit
def test_create_processing_job_registers_created() -> None:
    job = logic.create_processing_job(
        asset_id=uuid4(),
        scope=AssetScope(organization_id=uuid4(), namespace="default"),
        operation="transcribe",
        schema_version=1,
        spec={},
        execution={},
        fingerprint="fp",
        processor_version="1",
        result_version=1,
        now=NOW,
    )

    events = list(job.collect_events())
    assert len(events) == 1
    assert isinstance(events[0], ProcessingJobCreated)
    assert events[0].operation == "transcribe"
    assert events[0].job_id == job.id


@pytest.mark.unit
def test_cancel_running_registers_cancellation_requested_once() -> None:
    job = make_processing_job(status=ProcessingStatus.RUNNING)
    list(job.collect_events())

    job.request_cancellation(now=NOW)
    events = list(job.collect_events())

    assert [type(e) for e in events] == [ProcessingJobCancellationRequested]


@pytest.mark.unit
def test_repeat_cancel_emits_no_new_event() -> None:
    job = make_processing_job(status=ProcessingStatus.CANCELLING)
    list(job.collect_events())

    job.request_cancellation(now=NOW)

    assert list(job.collect_events()) == []


@pytest.mark.unit
def test_complete_registers_succeeded_once() -> None:
    job = make_processing_job(status=ProcessingStatus.RUNNING)
    list(job.collect_events())
    result = {"done": True}
    artifacts = (make_asset_ref(),)

    job.complete(result=result, artifacts=artifacts, now=NOW)
    events = list(job.collect_events())

    assert [type(e) for e in events] == [ProcessingJobSucceeded]


@pytest.mark.unit
def test_repeat_complete_emits_no_event() -> None:
    job = make_processing_job(status=ProcessingStatus.SUCCEEDED)
    list(job.collect_events())

    job.complete(result={"ok": True}, artifacts=job.artifacts, now=NOW)

    assert list(job.collect_events()) == []


@pytest.mark.unit
def test_fail_registers_failed() -> None:
    job = make_processing_job(status=ProcessingStatus.RUNNING)
    list(job.collect_events())

    job.fail(failure=ProcessingFailure(code="boom"), now=NOW)
    events = list(job.collect_events())

    assert [type(e) for e in events] == [ProcessingJobFailed]
