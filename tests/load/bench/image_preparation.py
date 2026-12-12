"""Нагрузочное сравнение Pillow vs pyvips для image preparation.

Запуск:
    uv sync --group imaging --group test
    uv run --group imaging --group test python tests/load/bench/image_preparation.py

Переменные окружения (опционально):
    BENCH_REPEAT          — повторов на точку (default 9)
    BENCH_WARMUP          — прогрев (default 2)
    BENCH_CONCURRENCY     — CSV уровней concurrency (default 1,2,4)
    BENCH_SIZES           — CSV размеров стороны в px (default 512,1024,2048,4096)
    BENCH_FORMATS         — CSV форматов (default jpeg,png,webp)
    BENCH_OUT             — путь к JSON-отчёту (default отсутствует)
"""

from __future__ import annotations

import asyncio
import gc
import json
import os
import statistics
import sys
import threading
import time
import tracemalloc
from collections.abc import Awaitable, Callable, Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict, dataclass
from io import BytesIO
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import psutil
from PIL import Image, ImageDraw

from src.infra.imaging.pillow import PillowConfig, PillowImagePreparer
from src.infra.imaging.vips import PyVipsConfig, PyVipsImagePreparer

PrepareFn = Callable[[bytes], Awaitable[object]]

REPEAT = int(os.getenv("BENCH_REPEAT", "9"))
WARMUP = int(os.getenv("BENCH_WARMUP", "2"))
CONCURRENCY_LEVELS = tuple(int(value) for value in os.getenv("BENCH_CONCURRENCY", "1,2,4").split(",") if value)
SIZES = tuple(int(value) for value in os.getenv("BENCH_SIZES", "512,1024,2048,4096").split(",") if value)
FORMATS = tuple(value.strip().lower() for value in os.getenv("BENCH_FORMATS", "jpeg,png,webp").split(",") if value)
OUT_PATH = os.getenv("BENCH_OUT")

_PROCESS = psutil.Process(os.getpid())


@dataclass(frozen=True, slots=True)
class Sample:
    backend: str
    fmt: str
    size: int
    concurrency: int
    elapsed_ms: float
    rss_delta_mb: float
    rss_peak_mb: float
    peak_tracemalloc_mb: float
    output_bytes: int


def percentile(values: Sequence[float], p: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    index = min(len(ordered) - 1, max(0, round((p / 100) * (len(ordered) - 1))))
    return ordered[index]


def _rss_mb() -> float:
    return _PROCESS.memory_info().rss / (1024 * 1024)


class _PeakRssSampler:
    """Плотный sampling RSS на время одной операции (native heap Pillow/libvips)."""

    def __init__(self, *, interval_s: float = 0.005) -> None:
        self._interval_s = interval_s
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._baseline = 0.0
        self._peak = 0.0

    def __enter__(self) -> _PeakRssSampler:
        self._baseline = _rss_mb()
        self._peak = self._baseline
        self._stop.clear()
        self._thread = threading.Thread(target=self._run, name="bench-rss", daemon=True)
        self._thread.start()
        return self

    def __exit__(self, *_exc: object) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=2)
            self._thread = None
        self._peak = max(self._peak, _rss_mb())

    def _run(self) -> None:
        while not self._stop.is_set():
            self._peak = max(self._peak, _rss_mb())
            self._stop.wait(self._interval_s)

    @property
    def delta_mb(self) -> float:
        return max(0.0, self._peak - self._baseline)

    @property
    def peak_mb(self) -> float:
        return self._peak


def build_fixture(fmt: str, size: int) -> bytes:
    """Синтетический fixture: градиент + текст + альфа (для PNG/WEBP)."""
    mode = "RGBA" if fmt in {"png", "webp"} else "RGB"
    image = Image.new(mode, (size, size))
    draw = ImageDraw.Draw(image)

    for y in range(size):
        tone = int(255 * y / max(size - 1, 1))
        if mode == "RGBA":
            draw.line([(0, y), (size, y)], fill=(tone, 255 - tone, (tone * 2) % 256, 200))
        else:
            draw.line([(0, y), (size, y)], fill=(tone, 255 - tone, (tone * 2) % 256))

    margin = max(8, size // 32)
    outline = (255, 64, 64) if mode == "RGB" else (255, 64, 64, 255)
    text_fill = (0, 0, 0) if mode == "RGB" else (0, 0, 0, 255)
    draw.rectangle(
        (margin, margin, size - margin, size - margin),
        outline=outline,
        width=max(2, size // 256),
    )
    draw.text((margin * 2, margin * 2), f"{fmt.upper()} {size}x{size}", fill=text_fill)

    buffer = BytesIO()
    save_kwargs: dict[str, object] = {"format": fmt.upper()}
    if fmt == "jpeg":
        save_kwargs["quality"] = 85
    elif fmt == "webp":
        save_kwargs["quality"] = 85
        save_kwargs["lossless"] = False
    image.save(buffer, **save_kwargs)
    return buffer.getvalue()


def summarize(samples: Sequence[Sample]) -> str:
    latency = [sample.elapsed_ms for sample in samples]
    rss = [sample.rss_delta_mb for sample in samples]
    rss_peak = [sample.rss_peak_mb for sample in samples]
    py_peak = [sample.peak_tracemalloc_mb for sample in samples]
    return (
        f"p50={statistics.median(latency):7.2f}ms  "
        f"p95={percentile(latency, 95):7.2f}ms  "
        f"mean={statistics.fmean(latency):7.2f}ms  "
        f"rssΔ={statistics.fmean(rss):6.1f}MB  "
        f"rssPeak={statistics.fmean(rss_peak):6.1f}MB  "
        f"py={statistics.fmean(py_peak):5.1f}MB"
    )


async def _run_batch(prepare: PrepareFn, payloads: Sequence[bytes]) -> list[object]:
    return list(await asyncio.gather(*(prepare(payload) for payload in payloads)))


async def measure(
    *,
    backend: str,
    prepare: PrepareFn,
    fmt: str,
    size: int,
    concurrency: int,
    payload: bytes,
) -> list[Sample]:
    payloads = tuple(payload for _ in range(concurrency))

    for _ in range(WARMUP):
        await _run_batch(prepare, payloads)

    samples: list[Sample] = []
    for _ in range(REPEAT):
        gc.collect()
        tracemalloc.start()
        with _PeakRssSampler() as rss:
            started = time.perf_counter()
            results = await _run_batch(prepare, payloads)
            elapsed_ms = (time.perf_counter() - started) * 1000
        _, peak = tracemalloc.get_traced_memory()
        tracemalloc.stop()

        if len(results) != concurrency:
            raise RuntimeError(f"{backend}: expected {concurrency} results, got {len(results)}")

        output_bytes = sum(getattr(result, "content").__len__() for result in results) // concurrency  # noqa: B009
        samples.append(
            Sample(
                backend=backend,
                fmt=fmt,
                size=size,
                concurrency=concurrency,
                elapsed_ms=elapsed_ms,
                rss_delta_mb=rss.delta_mb,
                rss_peak_mb=rss.peak_mb,
                peak_tracemalloc_mb=peak / (1024 * 1024),
                output_bytes=output_bytes,
            )
        )
    return samples


def build_backends(concurrency: int) -> list[tuple[str, PrepareFn, ThreadPoolExecutor]]:
    # Лимиты чуть выше дефолтных, чтобы включать 4096² в матрицу нагрузочных точек.
    shared = {
        "max_concurrent_preparations": concurrency,
        "max_pixels": 20_000_000,
        "max_width": 12_000,
        "max_height": 12_000,
    }
    pillow_config = PillowConfig(**shared)
    vips_config = PyVipsConfig(**shared)

    pillow_executor = ThreadPoolExecutor(max_workers=concurrency, thread_name_prefix="bench-pillow")
    vips_executor = ThreadPoolExecutor(max_workers=concurrency, thread_name_prefix="bench-vips")

    pillow = PillowImagePreparer(pillow_config, executor=pillow_executor)
    vips = PyVipsImagePreparer(vips_config, executor=vips_executor)

    return [
        ("pillow", pillow.prepare, pillow_executor),
        ("pyvips", vips.prepare, vips_executor),
    ]


def print_verdict(samples: Sequence[Sample]) -> None:
    print()
    print("Verdict (p95 latency / mean RSS delta, concurrency=1, size=2048):")
    target = [sample for sample in samples if sample.concurrency == 1 and sample.size == 2048]
    if not target:
        target = [sample for sample in samples if sample.concurrency == 1]
    by_backend: dict[str, list[Sample]] = {}
    for sample in target:
        by_backend.setdefault(sample.backend, []).append(sample)

    if "pillow" not in by_backend or "pyvips" not in by_backend:
        print("  Not enough data for recommendation.")
        return

    pillow_p95 = percentile([s.elapsed_ms for s in by_backend["pillow"]], 95)
    vips_p95 = percentile([s.elapsed_ms for s in by_backend["pyvips"]], 95)
    pillow_rss = statistics.fmean([s.rss_delta_mb for s in by_backend["pillow"]])
    vips_rss = statistics.fmean([s.rss_delta_mb for s in by_backend["pyvips"]])
    pillow_rss_peak = statistics.fmean([s.rss_peak_mb for s in by_backend["pillow"]])
    vips_rss_peak = statistics.fmean([s.rss_peak_mb for s in by_backend["pyvips"]])

    latency_delta = ((vips_p95 - pillow_p95) / pillow_p95) * 100 if pillow_p95 else 0.0
    rss_delta = ((vips_rss - pillow_rss) / pillow_rss) * 100 if pillow_rss else 0.0

    print(
        f"  pillow  p95={pillow_p95:7.2f}ms  rssΔ={pillow_rss:6.1f}MB  rssPeak={pillow_rss_peak:6.1f}MB"
    )
    print(
        f"  pyvips  p95={vips_p95:7.2f}ms  rssΔ={vips_rss:6.1f}MB  rssPeak={vips_rss_peak:6.1f}MB"
    )
    print(f"  pyvips vs pillow: latency {latency_delta:+.1f}%, rssΔ {rss_delta:+.1f}%")
    print()

    faster = "pyvips" if vips_p95 < pillow_p95 else "pillow"
    leaner = "pyvips" if vips_rss < pillow_rss else "pillow"
    latency_gain = abs(latency_delta)
    if faster == leaner and latency_gain >= 15:
        print(f"Recommendation: prefer {faster} (faster and leaner, latency gain={latency_gain:.1f}%).")
    elif latency_gain >= 25 and (faster == "pyvips" or rss_delta < 30):
        print(f"Recommendation: prefer {faster} for throughput (latency gain={latency_gain:.1f}%).")
    elif leaner != faster and abs(rss_delta) >= 25:
        print(
            f"Recommendation: prefer {leaner} if memory-bound; "
            f"prefer {faster} if latency-bound (latency {latency_delta:+.1f}%, rssΔ {rss_delta:+.1f}%)."
        )
    else:
        print(
            f"Recommendation: difference is small "
            f"(latency {latency_delta:+.1f}%, rssΔ {rss_delta:+.1f}%) — choose by ops complexity / deps."
        )


async def run() -> list[Sample]:
    fixtures = {(fmt, size): build_fixture(fmt, size) for fmt in FORMATS for size in SIZES}
    print("Fixtures:")
    for (fmt, size), payload in sorted(fixtures.items()):
        print(f"  {fmt:<5} {size:>4}px  {len(payload) / 1024:8.1f} KiB")
    print()

    header = f"{'backend':<8} {'fmt':<5} {'size':>4} {'c':>2}  timing / memory"
    print(header)
    print("-" * 96)

    all_samples: list[Sample] = []
    for concurrency in CONCURRENCY_LEVELS:
        backends = build_backends(concurrency)
        # noinspection PyUnreachableCode
        try:
            for fmt in FORMATS:
                for size in SIZES:
                    payload = fixtures[(fmt, size)]
                    for backend, prepare, _executor in backends:
                        samples = await measure(
                            backend=backend,
                            prepare=prepare,
                            fmt=fmt,
                            size=size,
                            concurrency=concurrency,
                            payload=payload,
                        )
                        all_samples.extend(samples)
                        print(f"{backend:<8} {fmt:<5} {size:>4} {concurrency:>2}  {summarize(samples)}")
                print("-" * 96)
        finally:
            for _backend, _prepare, executor in backends:
                executor.shutdown(wait=True, cancel_futures=False)

    return all_samples


def _ensure_pyvips() -> None:
    try:
        import pyvips
    except OSError as exc:
        print(
            "pyvips imported but libvips shared library is missing.\n"
            "Windows: winget install libvips.libvips  (then restart shell / add bin to PATH)\n"
            "Linux:   apt install libvips42\n"
            f"Details: {exc}",
            file=sys.stderr,
        )
        raise SystemExit(2) from exc


def main() -> None:
    _ensure_pyvips()
    samples = asyncio.run(run())
    print_verdict(samples)

    if OUT_PATH:
        path = Path(OUT_PATH)
        path.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            "repeat": REPEAT,
            "warmup": WARMUP,
            "concurrency": list(CONCURRENCY_LEVELS),
            "sizes": list(SIZES),
            "formats": list(FORMATS),
            "samples": [asdict(sample) for sample in samples],
        }
        path.write_text(json.dumps(payload, indent=2), encoding="utf-8")
        print(f"\nWrote JSON report to {path}")


if __name__ == "__main__":
    main()
