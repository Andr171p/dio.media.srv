"""Start ManagedStack with OTEL → collector, run k6, keep stack for Grafana scrapes."""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
REPORT_DIR = ROOT / "tests" / "load" / "harness" / "reports"


def _run_k6(scenario: str, env: dict[str, str], extra: dict[str, str]) -> tuple[int, Path]:
    merged = {**env, **extra}
    path = ROOT / "tests" / "load" / "scenarios" / scenario
    summary = REPORT_DIR / f"{Path(scenario).stem}-summary.json"
    cmd = ["k6", "run", "--summary-export", str(summary), str(path)]
    print(f"\n=== k6 {scenario} ===", flush=True)
    return subprocess.call(cmd, cwd=str(ROOT), env=merged), summary


def main() -> int:
    parser = argparse.ArgumentParser(description="Load session with OTEL → Grafana")
    parser.add_argument("--keep-seconds", type=int, default=90, help="Keep stack up after load for Grafana")
    parser.add_argument("--rate", default="5")
    parser.add_argument("--duration", default="60s")
    parser.add_argument("--burst-iterations", default="40")
    parser.add_argument("--burst-vus", default="10")
    args = parser.parse_args()

    if shutil.which("k6") is None:
        print("k6 not found on PATH", file=sys.stderr)
        return 2

    from tests.e2e.harness.stack import DEFAULT_HOST, DEFAULT_PORT, ManagedStack, infra_available

    if not infra_available():
        print("Compose infra not reachable (Postgres/Temporal/S3)", file=sys.stderr)
        return 2

    # Option A: app → OTLP HTTP → collector → Prometheus → Grafana
    os.environ["OBSERVABILITY_ENABLED"] = "true"
    os.environ["OTEL_EXPORTER_OTLP_ENDPOINT"] = os.getenv(
        "OTEL_EXPORTER_OTLP_ENDPOINT",
        "http://127.0.0.1:4318",
    )
    os.environ.setdefault("OTEL_SERVICE_NAME", "media-api")
    # Faster scrape visibility during short load windows.
    os.environ.setdefault("OTEL_METRIC_EXPORT_INTERVAL", "5000")

    # Throughput-oriented worker settings for the measurement run.
    os.environ.setdefault("TEMPORAL_MAX_CONCURRENT_ACTIVITIES", "32")
    os.environ.setdefault("TRANSCRIPTION_WORKER_MAX_CONCURRENT_ACTIVITIES", "32")
    os.environ.setdefault("TRANSCRIPTION_WORKER_MAX_CONCURRENT_WORKFLOW_TASKS", "32")
    os.environ.setdefault("PROCESSING_WORKER_MAX_CONCURRENT_ACTIVITIES", "64")
    os.environ.setdefault("MEDIA_E2E_TRANSCRIPTION_REPLICAS", "2")

    REPORT_DIR.mkdir(parents=True, exist_ok=True)
    stack = ManagedStack(base_url=f"http://{DEFAULT_HOST}:{DEFAULT_PORT}")
    print("Starting ManagedStack (OTEL enabled)…", flush=True)
    stack.start()
    base_env = os.environ.copy()
    base_env.update(
        {
            "BASE_URL": stack.base_url,
            "TOKEN": stack.token,
            "NAMESPACE": stack.namespace,
        }
    )

    dashboards = {
        "Grafana Media Processing": "http://localhost:3000/d/media-processing/media-processing?orgId=1&from=now-30m&to=now&refresh=5s",
        "Grafana Media Load Overview": "http://localhost:3000/d/media-load-overview/media-load-overview?orgId=1&from=now-30m&to=now&refresh=5s",
        "Grafana home": "http://localhost:3000/?orgId=1",
        "Prometheus targets": "http://localhost:9090/targets",
        "OTEL collector metrics": "http://localhost:8889/metrics",
        "Temporal UI": "http://localhost:8088",
        "Media API": stack.base_url,
        "Simulator counters": f"{stack.simulator_url}/__admin/counters",
    }
    print("\nDashboards (login Grafana: admin/admin):", flush=True)
    for name, url in dashboards.items():
        print(f"  - {name}: {url}", flush=True)

    from tests.load.harness.memory import MemorySampler

    samplers: list[tuple[str, MemorySampler]] = []
    for name, process in stack.processes_named("workers-transcription"):
        assert process.pid is not None
        sampler = MemorySampler(process.pid, interval_s=1.0)
        sampler.start()
        samplers.append((name, sampler))
        print(f"MemorySampler → {name} pid={process.pid}", flush=True)

    codes: list[int] = []
    try:
        code, summary = _run_k6(
            "processing-short.js",
            base_env,
            {"RATE": args.rate, "DURATION": args.duration, "JOB_TIMEOUT_MS": "180000"},
        )
        codes.append(code)
        _print_summary(summary)

        code, summary = _run_k6(
            "processing-burst.js",
            base_env,
            {"ITERATIONS": args.burst_iterations, "VUS": args.burst_vus},
        )
        codes.append(code)
        _print_summary(summary)

        _probe_otel()
        if args.keep_seconds > 0:
            print(
                f"\nKeeping stack {args.keep_seconds}s for Grafana/Prometheus scrapes…",
                flush=True,
            )
            time.sleep(args.keep_seconds)
        return 0 if all(c == 0 for c in codes) else 1
    finally:
        for name, sampler in samplers:
            samples = sampler.stop()
            summary = sampler.summary()
            csv_path = REPORT_DIR / f"memory-{name.replace('.log', '')}.csv"
            sampler.write_csv(csv_path)
            print(
                f"Memory {name}: samples={len(samples)} "
                f"rss_min={summary['rss_min_mb']:.1f} "
                f"rss_max={summary['rss_max_mb']:.1f} "
                f"rss_delta={summary['rss_delta_mb']:.1f} MB → {csv_path}",
                flush=True,
            )
            if summary["rss_delta_mb"] > 150:
                print(f"WARNING: {name} rss_delta_mb>{150}", flush=True)
        print("\nStopping ManagedStack…", flush=True)
        stack.stop()
        print("Grafana/Prometheus/collector remain up.", flush=True)


def _print_summary(path: Path) -> None:
    if not path.exists():
        return
    data = json.loads(path.read_text(encoding="utf-8"))
    metrics = data.get("metrics", {})
    interesting = [
        "http_reqs",
        "http_req_failed",
        "http_req_duration",
        "iterations",
        "dropped_iterations",
        "processing_time_to_succeeded_ms",
        "checks",
    ]
    print(f"Summary {path.name}:", flush=True)
    for key in interesting:
        if key not in metrics:
            continue
        m = metrics[key]
        print(f"  {key}: {m.get('values', m)}", flush=True)


def _probe_otel() -> None:
    try:
        import httpx

        r = httpx.get("http://127.0.0.1:8889/metrics", timeout=5.0)
        lines = [ln for ln in r.text.splitlines() if ln.startswith("otel_") or ln.startswith("# TYPE otel_")]
        print(f"collector /metrics → {r.status_code}; otel_* sample lines={len(lines)}", flush=True)
        for ln in lines[:15]:
            print(f"  {ln}", flush=True)
    except Exception as exc:  # noqa: BLE001
        print(f"collector metrics probe failed: {exc}", flush=True)


if __name__ == "__main__":
    raise SystemExit(main())
