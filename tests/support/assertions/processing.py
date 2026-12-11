"""Reusable assertions for ProcessingJob guarantees."""

from collections.abc import Sequence

from src.domain.processing import ProcessingJob, ProcessingStatus


def assert_job_status(job: ProcessingJob, expected: ProcessingStatus) -> None:
    assert job.status == expected, f"Expected {expected}, got {job.status}"


def assert_event_types(events: Sequence[object], *expected_types: str) -> None:
    actual = [getattr(event, "event_type", type(event).__name__) for event in events]
    assert actual == list(expected_types), f"Expected {expected_types}, got {actual}"
