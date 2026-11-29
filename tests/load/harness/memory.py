from __future__ import annotations

import csv
import threading
import time
from dataclasses import dataclass
from pathlib import Path

import psutil


@dataclass(frozen=True, slots=True)
class MemorySample:
    elapsed_s: float
    rss_mb: float
    vms_mb: float


class MemorySampler:
    """Периодический sampling RSS целевого процесса."""

    def __init__(self, pid: int, *, interval_s: float = 1.0) -> None:
        self._process = psutil.Process(pid)
        self._interval_s = interval_s
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._samples: list[MemorySample] = []
        self._started_at = 0.0

    def start(self) -> None:
        self._started_at = time.perf_counter()
        self._samples.clear()
        self._stop.clear()
        self._thread = threading.Thread(target=self._run, name="memory-sampler", daemon=True)
        self._thread.start()

    def stop(self) -> list[MemorySample]:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=5)
            self._thread = None
        return list(self._samples)

    @staticmethod
    def _tree_memory(process: psutil.Process) -> tuple[float, float]:
        rss = 0
        vms = 0
        processes = [process, *process.children(recursive=True)]
        for item in processes:
            try:
                mem = item.memory_info()
            except psutil.Error:
                continue
            rss += mem.rss
            vms += mem.vms
        return rss / (1024 * 1024), vms / (1024 * 1024)

    def _run(self) -> None:
        while not self._stop.is_set():
            try:
                rss_mb, vms_mb = self._tree_memory(self._process)
            except psutil.Error:
                break
            self._samples.append(
                MemorySample(
                    elapsed_s=time.perf_counter() - self._started_at,
                    rss_mb=rss_mb,
                    vms_mb=vms_mb,
                )
            )
            self._stop.wait(self._interval_s)

    def summary(self) -> dict[str, float]:
        if not self._samples:
            return {"samples": 0, "rss_min_mb": 0, "rss_max_mb": 0, "rss_delta_mb": 0}
        rss = [sample.rss_mb for sample in self._samples]
        return {
            "samples": float(len(rss)),
            "rss_min_mb": min(rss),
            "rss_max_mb": max(rss),
            "rss_delta_mb": max(rss) - min(rss),
        }

    def write_csv(self, path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("w", newline="", encoding="utf-8") as handle:
            writer = csv.DictWriter(handle, fieldnames=("elapsed_s", "rss_mb", "vms_mb"))
            writer.writeheader()
            for sample in self._samples:
                writer.writerow(
                    {
                        "elapsed_s": f"{sample.elapsed_s:.2f}",
                        "rss_mb": f"{sample.rss_mb:.2f}",
                        "vms_mb": f"{sample.vms_mb:.2f}",
                    }
                )
