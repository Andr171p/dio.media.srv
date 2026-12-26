"""Guarantees progress reports are throttled, forceable, and never raise."""

from __future__ import annotations

import pytest

from src.application.processing.progress import ThrottledProgressReporter, progressed_event
from src.domain.processing import ProcessingStatus
from src.domain.processing.events import ProcessingJobProgressed
from tests.support.factories.processing import make_processing_job

pytestmark = pytest.mark.unit


class _RecordingPublisher:
    def __init__(self, *, fail: bool = False) -> None:
        self.events: list[object] = []
        self.fail = fail

    async def __call__(self, events) -> None:
        if self.fail:
            raise RuntimeError("broker unavailable")
        self.events.extend(events)


@pytest.mark.asyncio
async def test_progress_is_skipped_when_throttled() -> None:
    job = make_processing_job(status=ProcessingStatus.RUNNING)
    publisher = _RecordingPublisher()
    reporter = ThrottledProgressReporter(publisher, min_interval_s=60.0)
    event = progressed_event(job, phase="recognizing", completed=1, total=4)

    await reporter.report(event, force=True)
    await reporter.report(event, force=False)

    assert len(publisher.events) == 1


@pytest.mark.asyncio
async def test_progress_force_bypasses_throttle() -> None:
    job = make_processing_job(status=ProcessingStatus.RUNNING)
    publisher = _RecordingPublisher()
    reporter = ThrottledProgressReporter(publisher, min_interval_s=60.0)

    await reporter.report(progressed_event(job, phase="preparing"), force=True)
    await reporter.report(progressed_event(job, phase="assembling"), force=True)

    assert [event.phase for event in publisher.events if isinstance(event, ProcessingJobProgressed)] == [
        "preparing",
        "assembling",
    ]


@pytest.mark.asyncio
async def test_progress_publish_failure_does_not_raise() -> None:
    job = make_processing_job(status=ProcessingStatus.RUNNING)
    reporter = ThrottledProgressReporter(_RecordingPublisher(fail=True), min_interval_s=0.0)

    await reporter.report(progressed_event(job, phase="recognizing"), force=True)


@pytest.mark.asyncio
async def test_first_progress_is_sent_when_monotonic_below_interval(monkeypatch: pytest.MonkeyPatch) -> None:
    job = make_processing_job(status=ProcessingStatus.RUNNING)
    publisher = _RecordingPublisher()
    reporter = ThrottledProgressReporter(publisher, min_interval_s=60.0)
    monkeypatch.setattr("src.application.processing.progress.time.monotonic", lambda: 1.0)

    await reporter.report(progressed_event(job, phase="recognizing"), force=False)

    assert len(publisher.events) == 1


@pytest.mark.asyncio
async def test_progress_is_tracked_per_job() -> None:
    first = make_processing_job(status=ProcessingStatus.RUNNING)
    second = make_processing_job(status=ProcessingStatus.RUNNING)
    publisher = _RecordingPublisher()
    reporter = ThrottledProgressReporter(publisher, min_interval_s=60.0)

    await reporter.report(progressed_event(first, phase="recognizing"), force=False)
    await reporter.report(progressed_event(second, phase="recognizing"), force=False)

    assert {event.job_id for event in publisher.events if isinstance(event, ProcessingJobProgressed)} == {
        first.id,
        second.id,
    }
