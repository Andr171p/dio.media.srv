"""Start ManagedStack, run k6 processing scenarios, print dashboard links, stop stack."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
REPORT_DIR = ROOT / "tests" / "load" / "harness" / "reports"


def _run_k6(scenario: str, env: dict[str, str], extra: dict[str, str]) -> int:
    merged = {**env, **extra}
    path = ROOT / "tests" / "load" / "scenarios" / scenario
    summary = REPORT_DIR / f"{Path(scenario).stem}-summary.json"
    cmd = [
        "k6",
        "run",
        "--summary-export",
        str(summary),
        str(path),
    ]
    print(f"\n=== k6 {scenario} ===", flush=True)
    return subprocess.call(cmd, cwd=str(ROOT), env=merged), summary


def main() -> int:
    if shutil.which("k6") is None:
        print("k6 not found on PATH", file=sys.stderr)
        return 2

    from tests.e2e.harness.stack import DEFAULT_HOST, DEFAULT_PORT, ManagedStack, infra_available

    if not infra_available():
        print("Compose infra not reachable (Postgres/Temporal/S3)", file=sys.stderr)
        return 2

    REPORT_DIR.mkdir(parents=True, exist_ok=True)
    stack = ManagedStack(base_url=f"http://{DEFAULT_HOST}:{DEFAULT_PORT}")
    print("Starting ManagedStack…", flush=True)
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
        "Grafana Media Load Overview": "http://localhost:3000/d/media-load-overview/media-load-overview",
        "Grafana home": "http://localhost:3000/?orgId=1",
        "Prometheus": "http://localhost:9090",
        "Prometheus media-api targets": "http://localhost:9090/targets",
        "Temporal UI": "http://localhost:8088",
        "Media API": stack.base_url,
        "Simulator admin": f"{stack.simulator_url}/__admin/counters",
    }
    print("\nDashboards (stack live during load):", flush=True)
    for name, url in dashboards.items():
        print(f"  - {name}: {url}", flush=True)

    codes: list[int] = []
    try:
        # Steady short processing
        code, summary = _run_k6(
            "processing-short.js",
            base_env,
            {"RATE": "5", "DURATION": "60s", "JOB_TIMEOUT_MS": "180000"},
        )
        codes.append(code)
        _print_summary(summary)

        # Burst
        code, summary = _run_k6(
            "processing-burst.js",
            base_env,
            {"ITERATIONS": "40", "VUS": "10"},
        )
        codes.append(code)
        _print_summary(summary)

        # Brief pause so last scrapes land in Prometheus
        time.sleep(5)
        _probe_metrics(stack.base_url)
        return 0 if all(c == 0 for c in codes) else 1
    finally:
        print("\nStopping ManagedStack…", flush=True)
        stack.stop()
        print("Grafana/Prometheus remain up — open links above.", flush=True)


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
        "processing_time_to_succeeded_ms",
        "checks",
    ]
    print(f"Summary {path.name}:", flush=True)
    for key in interesting:
        if key not in metrics:
            continue
        m = metrics[key]
        values = m.get("values", m)
        print(f"  {key}: {values}", flush=True)


def _probe_metrics(base_url: str) -> None:
    try:
        import httpx

        r = httpx.get(f"{base_url}/metrics", timeout=5.0)
        print(f"/metrics → {r.status_code} ({len(r.content)} bytes)", flush=True)
    except Exception as exc:  # noqa: BLE001
        print(f"/metrics probe failed: {exc}", flush=True)


if __name__ == "__main__":
    raise SystemExit(main())
