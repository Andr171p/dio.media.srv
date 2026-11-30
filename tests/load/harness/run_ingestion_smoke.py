"""Ingestion Time-to-Ready smoke against managed Media Core stack (API+workers+relay).

Example:
    uv run python tests/load/harness/run_ingestion_smoke.py

Env:
    RATE (default 2), DURATION (default 1m), FILE_SIZE_BYTES (default 2048)
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from tests.e2e.harness.stack import DEFAULT_HOST, DEFAULT_PORT, ManagedStack, infra_available
from tests.load.harness.config import LOAD_DIR

K6_SCRIPT = LOAD_DIR / "scenarios" / "ingestion-ready.js"
REPORT_DIR = LOAD_DIR / "harness" / "reports"


def main() -> int:
    if shutil.which("k6") is None:
        raise RuntimeError("k6 is not installed or not in PATH")

    if not infra_available():
        print(
            "Compose infra not reachable (Postgres/Temporal/S3). "
            "Run `docker compose up -d` first.",
            file=sys.stderr,
        )
        return 2

    duration = os.getenv("DURATION", "5m")
    file_size = os.getenv("FILE_SIZE_BYTES", "2048")
    iterations = os.getenv("ITERATIONS", "9")
    vus = os.getenv("VUS", "3")

    report_dir = REPORT_DIR / f"ingestion-{time.strftime('%Y%m%d-%H%M%S')}"
    report_dir.mkdir(parents=True, exist_ok=True)
    summary_path = report_dir / "k6-ingestion-ready-summary.json"

    stack = ManagedStack(base_url=f"http://{DEFAULT_HOST}:{DEFAULT_PORT}")
    print(f"Starting managed stack at {stack.base_url}")
    stack.start()
    try:
        env = os.environ.copy()
        env.update(
            {
                "BASE_URL": stack.base_url,
                "TOKEN": stack.token,
                "NAMESPACE": stack.namespace,
                "EXECUTOR": os.getenv("EXECUTOR", "shared"),
                "ITERATIONS": iterations,
                "VUS": vus,
                "DURATION": duration,
                "FILE_SIZE_BYTES": file_size,
                "READY_TIMEOUT_MS": os.getenv("READY_TIMEOUT_MS", "120000"),
            }
        )
        print(
            f"\n=== k6 ingestion-ready shared-iterations "
            f"vus={vus} iterations={iterations} file={file_size}B ==="
        )
        completed = subprocess.run(
            [
                "k6",
                "run",
                "--summary-export",
                str(summary_path),
                str(K6_SCRIPT),
            ],
            cwd=str(ROOT),
            env=env,
            check=False,
        )
        print(f"\nReports: {report_dir}")
        return completed.returncode
    finally:
        stack.stop()


if __name__ == "__main__":
    sys.exit(main())
