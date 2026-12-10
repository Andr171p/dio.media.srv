"""Skeleton benchmark runner for real-model comparisons (not for default CI)."""

from __future__ import annotations

import argparse
import json
import time
from pathlib import Path


def main() -> None:
    parser = argparse.ArgumentParser(description="Benchmark transcription profiles (live providers)")
    parser.add_argument("--audio", type=Path, required=True, help="Path to WAV fixture")
    parser.add_argument("--profile", choices=("fast", "accurate"), default="fast")
    parser.add_argument("--out", type=Path, default=Path("benchmark-result.json"))
    args = parser.parse_args()

    # Placeholder: wire AiTunnel/SpeechKit + WER harness when golden transcripts exist.
    started = time.perf_counter()
    result = {
        "audio": str(args.audio),
        "profile": args.profile,
        "elapsed_ms": int((time.perf_counter() - started) * 1000),
        "status": "not_implemented",
        "note": "Provide MEDIA_LIVE credentials and implement compare loop; see tests/benchmarks/README.md",
    }
    args.out.write_text(json.dumps(result, indent=2), encoding="utf-8")
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
