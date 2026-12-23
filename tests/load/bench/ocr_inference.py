"""Inference load micro-bench для RapidOCR (CPU/RSS/throughput).

Не ходит в Temporal/API — только recognizer на синтетических PNG.

    uv sync --group ocr --group test
    uv run --group ocr --group test python tests/load/bench/ocr_inference.py
"""

from __future__ import annotations

import argparse
import asyncio
import json
import statistics
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from src.application.images.dtos import PreparedImage
from src.infra.providers.rapidocr import RapidOcrConfig, RapidOcrRecognizer

ROOT = Path(__file__).resolve().parents[2]
DATASET_IMAGE = ROOT / "benchmarks" / "ocr" / "datasets" / "dios-ocr-v1" / "images" / "1c-001.png"


def _prepared(path: Path) -> PreparedImage:
    from io import BytesIO

    from PIL import Image

    content = path.read_bytes()
    image = Image.open(BytesIO(content))
    return PreparedImage(content=content, mime_type="image/png", width=image.width, height=image.height)


async def _run(*, repeats: int, concurrency: int) -> dict:
    if not DATASET_IMAGE.is_file():
        raise SystemExit(f"Dataset image missing: {DATASET_IMAGE}. Run generate_dataset first.")

    config = RapidOcrConfig()
    if not config.detection_model_path.is_file():
        raise SystemExit(f"RapidOCR models missing under {config.model_dir}")

    executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="load-rapidocr")
    recognizer = RapidOcrRecognizer(config, executor=executor)
    image = _prepared(DATASET_IMAGE)
    latencies: list[float] = []

    async def one() -> None:
        started = time.perf_counter()
        await recognizer.recognize(image, model=config.model_revision, languages=("en", "ru"))
        latencies.append((time.perf_counter() - started) * 1000)

    try:
        # Warmup
        await one()
        latencies.clear()

        for _ in range(max(1, repeats // max(1, concurrency))):
            await asyncio.gather(*[one() for _ in range(concurrency)])
    finally:
        executor.shutdown(wait=True, cancel_futures=True)

    ordered = sorted(latencies)
    return {
        "provider": "rapidocr",
        "repeats": len(latencies),
        "concurrency": concurrency,
        "latency_ms_p50": ordered[len(ordered) // 2] if ordered else 0,
        "latency_ms_p95": ordered[int(0.95 * (len(ordered) - 1))] if ordered else 0,
        "latency_ms_mean": statistics.fmean(latencies) if latencies else 0,
        "images_per_minute": (60_000 / statistics.fmean(latencies)) if latencies else 0,
    }


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--repeats", type=int, default=8)
    parser.add_argument("--concurrency", type=int, default=1)
    parser.add_argument("--out", type=Path, default=None)
    args = parser.parse_args()
    result = asyncio.run(_run(repeats=args.repeats, concurrency=args.concurrency))
    print(json.dumps(result, indent=2))
    if args.out:
        args.out.write_text(json.dumps(result, indent=2), encoding="utf-8")


if __name__ == "__main__":
    main()
