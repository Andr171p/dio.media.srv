"""Process-wide Media metrics facade (OTEL Meter; no-op when SDK not configured)."""

from __future__ import annotations

from typing import Final

from functools import lru_cache

from opentelemetry import metrics

_METER_NAME: Final = "media.processing"


@lru_cache(maxsize=1)
def _meter() -> metrics.Meter:
    return metrics.get_meter(_METER_NAME)


class MediaMetrics:
    """Low-cardinality domain metrics for Grafana processing dashboards."""

    def __init__(self) -> None:
        meter = _meter()
        self._jobs_started = meter.create_counter(
            "media.processing.jobs.started",
            unit="1",
            description="Processing jobs that transitioned to running",
        )
        self._jobs_completed = meter.create_counter(
            "media.processing.jobs.completed",
            unit="1",
            description="Processing jobs that reached a terminal status",
        )
        self._job_duration = meter.create_histogram(
            "media.processing.job.duration",
            unit="ms",
            description="Wall time from job start to terminal status",
        )
        self._jobs_reused = meter.create_counter(
            "media.processing.jobs.reused",
            unit="1",
            description="Create requests that reused an existing job",
        )
        self._jobs_created = meter.create_counter(
            "media.processing.jobs.created",
            unit="1",
            description="Newly persisted processing jobs",
        )
        self._delete_blocked = meter.create_counter(
            "media.processing.delete_blocked",
            unit="1",
            description="Asset deletes rejected due to active processing jobs",
        )
        self._prepare_duration = meter.create_histogram(
            "media.transcription.prepare.duration",
            unit="ms",
            description="Audio prepare activity duration",
        )
        self._recognize_duration = meter.create_histogram(
            "media.transcription.recognize.duration",
            unit="ms",
            description="Chunk recognition activity duration",
        )
        self._chunks = meter.create_histogram(
            "media.transcription.chunks",
            unit="1",
            description="Prepared recognition chunk count per job",
        )
        self._provider_errors = meter.create_counter(
            "media.transcription.provider_errors",
            unit="1",
            description="Inference provider errors surfaced to Temporal",
        )
        self._purge_total = meter.create_counter(
            "media.processing.workspace_purge",
            unit="1",
            description="Processing workspace purge attempts",
        )
        self._purge_duration = meter.create_histogram(
            "media.processing.workspace_purge.duration",
            unit="ms",
            description="Processing workspace purge duration",
        )

    def job_started(self, *, operation: str) -> None:
        self._jobs_started.add(1, {"operation": operation})

    def job_completed(self, *, operation: str, status: str, duration_ms: float | None = None) -> None:
        attrs = {"operation": operation, "status": status}
        self._jobs_completed.add(1, attrs)
        if duration_ms is not None and duration_ms >= 0:
            self._job_duration.record(duration_ms, attrs)

    def job_created(self, *, operation: str) -> None:
        self._jobs_created.add(1, {"operation": operation})

    def job_reused(self, *, operation: str, reason: str) -> None:
        self._jobs_reused.add(1, {"operation": operation, "reason": reason})

    def delete_blocked(self) -> None:
        self._delete_blocked.add(1)

    def prepare_duration(self, duration_ms: float, *, chunks: int) -> None:
        self._prepare_duration.record(max(0.0, duration_ms))
        self._chunks.record(max(0, chunks))

    def recognize_duration(self, duration_ms: float, *, provider: str, mode: str) -> None:
        self._recognize_duration.record(max(0.0, duration_ms), {"provider": provider, "mode": mode})

    def provider_error(self, *, provider: str, error_type: str) -> None:
        self._provider_errors.add(1, {"provider": provider, "error_type": error_type})

    def workspace_purge(self, *, outcome: str, duration_ms: float) -> None:
        self._purge_total.add(1, {"outcome": outcome})
        self._purge_duration.record(max(0.0, duration_ms), {"outcome": outcome})


media_metrics = MediaMetrics()

__all__ = ["MediaMetrics", "media_metrics"]
