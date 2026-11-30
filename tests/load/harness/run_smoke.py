"""Локальный Control Plane smoke: fixtures → k6 phases → RSS summary.

Пример:
    uv run python tests/load/harness/run_smoke.py --start-api

API поднимается как ``tests.load.harness.app:app`` с dependency_overrides для auth
(без stub в production-коде).

Требования:
    - Postgres + S3 (docker compose)
    - k6 в PATH
    - S3_BUCKET=media-originals (если в .env только S3_ORIGINALS_BUCKET)
    - SRV_IAM_BASE_URL в .env (нужен при импорте IAM-клиента; для smoke не вызывается)
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from tests.load.harness.config import FIXTURES_PATH, LOAD_DIR, load_smoke_config
from tests.load.harness.memory import MemorySampler
from tests.load.harness.prepare_fixtures import prepare_fixtures, wait_for_api

SCENARIOS = ("prepare", "sign_parts", "batch_get", "complete")
K6_SCRIPT = LOAD_DIR / "scenarios" / "control-plane-smoke.js"
REPORT_DIR = LOAD_DIR / "harness" / "reports"


def _ensure_k6() -> str:
    path = shutil.which("k6")
    if path is None:
        raise RuntimeError("k6 is not installed or not in PATH")
    return path


def _apply_load_env() -> None:
    try:
        from dotenv import load_dotenv

        # override=True: pytest/conftest setdefault stubs must not shadow compose credentials.
        load_dotenv(ROOT / ".env", override=True)
    except ImportError:
        pass

    # DDF S3Config reads S3_BUCKET; compose/.env often only has S3_ORIGINALS_BUCKET.
    if not os.getenv("S3_BUCKET"):
        os.environ["S3_BUCKET"] = os.getenv("S3_ORIGINALS_BUCKET", "media-originals")
    # IAM client is constructed at import; smoke overrides get_current_auth and never calls it.
    os.environ.setdefault("SRV_IAM_BASE_URL", "http://127.0.0.1:9")
    # Local compose RustFS is on :9000; .env may still point at a leftover MinIO port.
    if os.getenv("S3_ENDPOINT_URL", "").rstrip("/").endswith(":19000"):
        os.environ["S3_ENDPOINT_URL"] = "http://localhost:9000"
        print("NOTE: S3_ENDPOINT_URL was :19000 — overridden to http://localhost:9000 for compose RustFS")
    if os.getenv("MEDIA_LOAD_DIRECT_S3", "1") == "1":
        os.environ["S3_PUBLIC_ENDPOINT_URL"] = os.getenv("S3_ENDPOINT_URL", "http://localhost:9000")

    print(
        "Storage:",
        os.getenv("S3_ENDPOINT_URL", "<unset>"),
        "bucket=",
        os.getenv("S3_BUCKET"),
        flush=True,
    )


def _start_api(host: str, port: int, *, log_path: Path) -> subprocess.Popen[bytes]:
    env = os.environ.copy()
    env.setdefault("S3_BUCKET", env.get("S3_ORIGINALS_BUCKET", "media-originals"))
    env.setdefault("SRV_IAM_BASE_URL", "http://127.0.0.1:9")
    log_path.parent.mkdir(parents=True, exist_ok=True)
    log_file = log_path.open("wb")
    process = subprocess.Popen(
        [
            sys.executable,
            "-m",
            "uvicorn",
            "tests.load.harness.app:app",
            "--host",
            host,
            "--port",
            str(port),
            "--log-level",
            "info",
        ],
        cwd=str(ROOT),
        env=env,
        stdout=log_file,
        stderr=subprocess.STDOUT,
    )
    process._load_log_file = log_file  # type: ignore[attr-defined]
    return process


def _stop_api(process: subprocess.Popen[bytes]) -> None:
    log_file = getattr(process, "_load_log_file", None)
    if process.poll() is None:
        process.terminate()
        try:
            process.wait(timeout=15)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait(timeout=5)
    if log_file is not None:
        log_file.close()


def _run_k6_phase(
    *,
    k6: str,
    scenario: str,
    config,
    fixtures: dict[str, object],
    report_dir: Path,
) -> int:
    env = os.environ.copy()
    env.update(
        {
            "BASE_URL": config.base_url,
            "TOKEN": config.token,
            "NAMESPACE": config.namespace,
            "UPLOAD_ID": str(fixtures["uploadId"]),
            "ASSET_IDS": ",".join(fixtures["assetIds"]),  # type: ignore[arg-type]
            "BATCH_SIZE": str(fixtures["signBatchSize"]),
            "RATE": str(config.rate),
            "DURATION": config.duration,
            "SCENARIO": scenario,
        }
    )
    summary_path = report_dir / f"k6-{scenario}-summary.json"
    command = [
        k6,
        "run",
        "--summary-export",
        str(summary_path),
        str(K6_SCRIPT),
    ]
    print(f"\n=== k6 scenario: {scenario} ===")
    completed = subprocess.run(command, cwd=str(ROOT), env=env, check=False)
    return completed.returncode


def _print_memory_report(sampler: MemorySampler, report_dir: Path) -> None:
    summary = sampler.summary()
    csv_path = report_dir / "memory.csv"
    sampler.write_csv(csv_path)
    print("\n=== Memory (API process RSS) ===")
    print(f"samples: {int(summary['samples'])}")
    print(f"rss_min_mb: {summary['rss_min_mb']:.1f}")
    print(f"rss_max_mb: {summary['rss_max_mb']:.1f}")
    print(f"rss_delta_mb: {summary['rss_delta_mb']:.1f}")
    print(f"csv: {csv_path}")
    if summary["rss_delta_mb"] > 100:
        print("NOTE: RSS grew >100 MiB during smoke — inspect for leaks / unbounded caches.")
    elif summary["rss_delta_mb"] > 30:
        print("NOTE: moderate RSS growth; compare with longer soak before judging a leak.")


async def _prepare(config) -> dict[str, object]:
    await wait_for_api(config)
    return await prepare_fixtures(config, output=FIXTURES_PATH)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--start-api", action="store_true", help="Start uvicorn in a subprocess")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8000)
    parser.add_argument(
        "--scenarios",
        default=",".join(SCENARIOS),
        help=f"Comma-separated phases (default: {','.join(SCENARIOS)})",
    )
    parser.add_argument("--skip-prepare", action="store_true", help="Reuse existing fixtures file")
    args = parser.parse_args(argv)

    _apply_load_env()
    k6 = _ensure_k6()
    config = load_smoke_config()
    if args.start_api:
        config = load_smoke_config()
        # rebuild with explicit URL from host/port
        from dataclasses import replace

        config = replace(config, base_url=f"http://{args.host}:{args.port}")

    report_dir = REPORT_DIR / time.strftime("%Y%m%d-%H%M%S")
    report_dir.mkdir(parents=True, exist_ok=True)

    api_process: subprocess.Popen[bytes] | None = None
    sampler: MemorySampler | None = None
    exit_code = 0
    api_log_path = report_dir / "api.log"

    try:
        if args.start_api:
            print(f"Starting API on {config.base_url} (tests.load.harness.app + auth override)")
            print(f"API log: {api_log_path}")
            api_process = _start_api(args.host, args.port, log_path=api_log_path)
            for _ in range(40):
                if api_process.poll() is not None:
                    raise RuntimeError(f"API exited early. See log: {api_log_path}")
                time.sleep(0.25)

        if args.skip_prepare and FIXTURES_PATH.exists():
            fixtures = json.loads(FIXTURES_PATH.read_text(encoding="utf-8"))
            print(f"Reusing fixtures: {FIXTURES_PATH}")
        else:
            print("Preparing fixtures...")
            fixtures = asyncio.run(_prepare(config))
            print(f"Fixtures written: {FIXTURES_PATH}")

        target_pid = api_process.pid if api_process is not None else None
        if target_pid is None:
            # Attach to existing listener on port if possible.
            import psutil

            for conn in psutil.net_connections(kind="inet"):
                if conn.laddr and conn.laddr.port == args.port and conn.status == "LISTEN" and conn.pid:
                    target_pid = conn.pid
                    break
        if target_pid is None:
            print("WARNING: API PID not found — memory sampling disabled")
        else:
            sampler = MemorySampler(target_pid, interval_s=1.0)
            sampler.start()
            print(f"Memory sampler attached to PID {target_pid}")

        scenarios = tuple(item.strip() for item in args.scenarios.split(",") if item.strip())
        for scenario in scenarios:
            if scenario not in SCENARIOS:
                raise ValueError(f"Unknown scenario: {scenario}")
            code = _run_k6_phase(
                k6=k6,
                scenario=scenario,
                config=config,
                fixtures=fixtures,
                report_dir=report_dir,
            )
            if code != 0:
                exit_code = code
                print(f"Scenario {scenario} failed with exit code {code}")

    finally:
        if sampler is not None:
            sampler.stop()
            _print_memory_report(sampler, report_dir)
            (report_dir / "memory-summary.json").write_text(
                json.dumps(sampler.summary(), indent=2),
                encoding="utf-8",
            )
        if api_process is not None:
            _stop_api(api_process)

    print(f"\nReports: {report_dir}")
    return exit_code


if __name__ == "__main__":
    sys.exit(main())
