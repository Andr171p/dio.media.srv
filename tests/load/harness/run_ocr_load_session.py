"""OCR (+ optional transcription) load session with RSS sampling on workers."""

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
        "ocr_time_to_succeeded_ms",
        "processing_time_to_succeeded_ms",
        "checks",
    ]
    print(f"Summary {path.name}:", flush=True)
    for key in interesting:
        if key not in metrics:
            continue
        print(f"  {key}: {metrics[key].get('values', metrics[key])}", flush=True)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--rate", default="3")
    parser.add_argument("--duration", default="45s")
    parser.add_argument("--keep-seconds", type=int, default=5)
    parser.add_argument("--with-transcription", action="store_true")
    args = parser.parse_args()

    if shutil.which("k6") is None:
        print("k6 not found on PATH", file=sys.stderr)
        return 2

    from tests.e2e.harness.stack import DEFAULT_HOST, DEFAULT_PORT, ManagedStack, infra_available
    from tests.load.harness.memory import MemorySampler

    if not infra_available():
        print("Compose infra not reachable", file=sys.stderr)
        return 2

    os.environ.setdefault("OBSERVABILITY_ENABLED", "true")
    os.environ.setdefault("OTEL_EXPORTER_OTLP_ENDPOINT", "http://127.0.0.1:4318")
    os.environ.setdefault("PROCESSING_MAX_SOURCE_SIZE_BYTES", str(16 * 1024 * 1024))
    os.environ.setdefault("TEMPORAL_MAX_CONCURRENT_ACTIVITIES", "16")
    os.environ.setdefault("PROCESSING_WORKER_MAX_CONCURRENT_ACTIVITIES", "32")

    dataset = ROOT / "tests" / "benchmarks" / "ocr" / "datasets" / "dios-ocr-v1" / "images" / "1c-001.png"
    if not dataset.is_file():
        from tests.benchmarks.ocr.generate_dataset import generate

        generate()

    REPORT_DIR.mkdir(parents=True, exist_ok=True)
    stack = ManagedStack(base_url=f"http://{DEFAULT_HOST}:{DEFAULT_PORT}")
    print("Starting ManagedStack…", flush=True)
    stack.start()

    base_env = os.environ.copy()
    base_env.update({"BASE_URL": stack.base_url, "TOKEN": stack.token, "NAMESPACE": stack.namespace})

    samplers: list[tuple[str, MemorySampler]] = []
    for pattern in ("workers-ocr", "workers-transcription", "workers-processing", "workers-media"):
        for name, process in stack.processes_named(pattern):
            if process.pid is None:
                continue
            sampler = MemorySampler(process.pid, interval_s=1.0)
            sampler.start()
            samplers.append((name, sampler))
            print(f"MemorySampler → {name} pid={process.pid}", flush=True)

    codes: list[int] = []
    try:
        code, summary = _run_k6(
            "processing-ocr.js",
            base_env,
            {"RATE": args.rate, "DURATION": args.duration, "JOB_TIMEOUT_MS": "180000"},
        )
        codes.append(code)
        _print_summary(summary)

        if args.with_transcription:
            code, summary = _run_k6(
                "processing-short.js",
                base_env,
                {"RATE": args.rate, "DURATION": args.duration, "JOB_TIMEOUT_MS": "180000"},
            )
            codes.append(code)
            _print_summary(summary)

        if args.keep_seconds > 0:
            time.sleep(args.keep_seconds)
        return 0 if all(c == 0 for c in codes) else 1
    finally:
        memory_report: dict[str, object] = {}
        for name, sampler in samplers:
            samples = sampler.stop()
            summary = sampler.summary()
            csv_path = REPORT_DIR / f"memory-{name.replace('.log', '')}.csv"
            sampler.write_csv(csv_path)
            memory_report[name] = summary
            print(
                f"Memory {name}: n={len(samples)} "
                f"rss_min={summary['rss_min_mb']:.1f} "
                f"rss_max={summary['rss_max_mb']:.1f} "
                f"rss_delta={summary['rss_delta_mb']:.1f} MB → {csv_path}",
                flush=True,
            )
            if summary["rss_delta_mb"] > 150:
                print(f"WARNING: {name} rss_delta_mb>{150}", flush=True)
        (REPORT_DIR / "ocr-load-memory.json").write_text(json.dumps(memory_report, indent=2), encoding="utf-8")
        print("Stopping ManagedStack…", flush=True)
        stack.stop()


if __name__ == "__main__":
    raise SystemExit(main())
