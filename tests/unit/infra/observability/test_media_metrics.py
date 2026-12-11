"""MediaMetrics is safe to call without a configured MeterProvider (no-op)."""

from __future__ import annotations

from src.infra.observability.metrics import MediaMetrics


def test_media_metrics_noop_without_provider() -> None:
    metrics = MediaMetrics()
    metrics.job_created(operation="transcribe")
    metrics.job_reused(operation="transcribe", reason="succeeded")
    metrics.job_started(operation="transcribe")
    metrics.job_completed(operation="transcribe", status="succeeded", duration_ms=12.5)
    metrics.delete_blocked()
    metrics.prepare_duration(10.0, chunks=2)
    metrics.recognize_duration(20.0, provider="aitunnel", mode="direct")
    metrics.provider_error(provider="yandex_cloud", error_type="invalid_response")
    metrics.workspace_purge(outcome="ok", duration_ms=3.0)
