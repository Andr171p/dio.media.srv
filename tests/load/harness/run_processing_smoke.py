"""Smoke runner: ManagedStack + k6 processing-short scenario."""

from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]


def main() -> int:
    parser = argparse.ArgumentParser(description="Run processing load smoke against managed e2e stack")
    parser.add_argument("--scenario", default="processing-short.js")
    parser.add_argument("--rate", default="2")
    parser.add_argument("--duration", default="30s")
    args = parser.parse_args()

    if shutil.which("k6") is None:
        print("k6 not found on PATH", file=sys.stderr)
        return 2

    from tests.e2e.harness.stack import DEFAULT_HOST, DEFAULT_PORT, ManagedStack, infra_available

    if not infra_available():
        print("Compose infra not reachable", file=sys.stderr)
        return 2

    stack = ManagedStack(base_url=f"http://{DEFAULT_HOST}:{DEFAULT_PORT}")
    stack.start()
    try:
        env = os.environ.copy()
        env["BASE_URL"] = stack.base_url
        env["TOKEN"] = stack.token
        env["NAMESPACE"] = stack.namespace
        env["RATE"] = args.rate
        env["DURATION"] = args.duration
        scenario = ROOT / "tests" / "load" / "scenarios" / args.scenario
        return subprocess.call(["k6", "run", str(scenario)], cwd=str(ROOT), env=env)
    finally:
        stack.stop()


if __name__ == "__main__":
    raise SystemExit(main())
