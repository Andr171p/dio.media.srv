"""Нагрузочная проверка гипотезы H3 для стадии video preparation.

Гипотеза H3:
    (a) выполнять ``_prepare_visual_frames`` и ``_prepare_audio`` конкурентно (``asyncio.gather``)
        вместо последовательного ожидания в ``prepare_video``;
    (b) в режимах FAST/BALANCED (``candidate_interval_ms >= 1000``) выставлять
        ``codec_context.skip_frame = "NONREF"``, чтобы не декодировать non-reference кадры (B-frames).
    Заявлено ускорение стадии подготовки на 35-50%.

Что измеряется (продуктовый код не меняется, варианты эмулируются только внутри процесса бенча):
    1. decode     — throughput реального ``PyAvVideoDecoder.candidates(...)`` без материализации:
                    wall, CPU процесса, число декодированных кадров и кандидатов, x-realtime.
                    Варианты: baseline / NONREF (подкласс с переопределённым ``_open``),
                    плюс sweep ``decoder_threads`` для режима BENCH_THREADS_MODE.
    2. correctness — lockstep-проход baseline и NONREF: дрейф timestamp кандидатов по тикам интервала,
                    разница сигнатур (pixel MAE), результат реального селектора (``_make_selector`` +
                    ``CoverageBudget``, как в ``prepare_frames``).
    3. stage      — эмуляция стадии подготовки на реальных блоках ``_prepare_visual_frames``
                    (``prepare_frames`` + PNG в temp workspace через ``run_video_preparation``) и
                    ``_prepare_audio`` (``FFmpegAudioProcessor.extract_synchronized``):
                    sequential (как в продукте) vs concurrent (asyncio.gather), baseline vs NONREF.
                    Выбранные кадры реального ``prepare_frames`` сравниваются между вариантами.

Запуск (PowerShell):
    uv run --group test --group onnx --group imaging --group ocr --group video `
        python tests/load/bench/video_preparation.py

Переменные окружения (опционально):
    BENCH_VIDEO                   — путь к реальному видео (без него — только синтетика)
    BENCH_RANGE_SECONDS           — длина обрабатываемого диапазона BENCH_VIDEO, с (default 600; 0 = до конца)
    BENCH_START_SECONDS           — начало диапазона BENCH_VIDEO, с (default 0)
    BENCH_CONTENT_TYPE            — content type для BENCH_VIDEO: general|screen_share (default screen_share)
    BENCH_SYNTHETIC               — 1/0, генерировать синтетику 1080p30 H.264 с B-frames (default 1)
    BENCH_SYNTHETIC_SECONDS       — длительность синтетики, с (default 120); content type всегда general
    BENCH_MODES                   — CSV режимов (default fast,balanced,accuracy)
    BENCH_PHASES                  — CSV фаз (default decode,correctness,stage)
    BENCH_REPEAT                  — повторов на точку, отчёт по p50 (default 3)
    BENCH_DECODER_THREADS         — CSV значений decoder_threads для sweep (default 1,2,4)
    BENCH_THREADS_MODE            — режим, в котором выполняется sweep потоков (default balanced)
    BENCH_NONREF_MIN_INTERVAL_MS  — минимальный candidate interval для NONREF (default 1000)
    BENCH_OUT                     — путь к JSON-отчёту (default отсутствует)

Синтетический клип кэшируется в ``%TEMP%/dio-media-bench``.
"""

from __future__ import annotations

from typing import Any

import asyncio
import gc
import json
import os
import statistics
import subprocess
import sys
import tempfile
import threading
import time
from collections.abc import Awaitable, Callable, Iterator, Sequence
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
from dataclasses import asdict, dataclass, field
from pathlib import Path
from uuid import uuid4

ROOT = Path(__file__).resolve().parents[3]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import anyio
import psutil

from src.application.transcription.dtos import TranscriptionSpec
from src.application.video.coverage_budget import CoverageBudget
from src.application.video.decoder import FrameCandidate
from src.application.video.dtos import SamplingPolicy
from src.application.video.execution import run_video_preparation
from src.application.video.preparation import LocalPreparedFrames
from src.application.video.probe import VideoInfo
from src.application.video.track_selection import select_video_stream
from src.application.video_analysis.config import VideoAnalysisConfig
from src.application.video_analysis.dtos import TimeRange, VideoAnalysisExecution, VideoAnalysisSpec
from src.application.video_analysis.operations import (
    DEFAULT_COVERAGE_WINDOW_MS,
    PREPARATION_VERSION,
    SAMPLING_VERSION,
    resolve_sampling_policy,
)
from src.application.video_analysis.preparation import (
    FramePreparationTask,
    _prepare_audio,
    _prepare_visual_frames,
)
from src.application.video_analysis.types import VideoAnalysisMode, VideoContentType
from src.infra.ffmpeg import MediaToolsConfig
from src.infra.ffmpeg.audio import FFmpegAudioProcessor
from src.infra.ffmpeg.video import FFprobeVideoProber
from src.infra.temporal.activities.video import _make_selector
from src.infra.video.decoders.av import PyAvConfig, PyAvVideoDecoder
from src.infra.video.scd import pixel_mae

VIDEO_PATH = os.getenv("BENCH_VIDEO")
RANGE_SECONDS = float(os.getenv("BENCH_RANGE_SECONDS", "600"))
START_SECONDS = float(os.getenv("BENCH_START_SECONDS", "0"))
CONTENT_TYPE = VideoContentType(os.getenv("BENCH_CONTENT_TYPE", "screen_share"))
SYNTHETIC_ENABLED = os.getenv("BENCH_SYNTHETIC", "1") != "0"
SYNTHETIC_SECONDS = int(os.getenv("BENCH_SYNTHETIC_SECONDS", "120"))
MODES = tuple(
    VideoAnalysisMode(value.strip()) for value in os.getenv("BENCH_MODES", "fast,balanced,accuracy").split(",") if value
)
PHASES = frozenset(value.strip() for value in os.getenv("BENCH_PHASES", "decode,correctness,stage").split(",") if value)
REPEAT = int(os.getenv("BENCH_REPEAT", "3"))
DECODER_THREADS = tuple(int(value) for value in os.getenv("BENCH_DECODER_THREADS", "1,2,4").split(",") if value)
THREADS_MODE = VideoAnalysisMode(os.getenv("BENCH_THREADS_MODE", "balanced"))
NONREF_MIN_INTERVAL_MS = int(os.getenv("BENCH_NONREF_MIN_INTERVAL_MS", "1000"))
OUT_PATH = os.getenv("BENCH_OUT")

NONREF = "NONREF"

_PROCESS = psutil.Process(os.getpid())

MEDIA_TOOLS = MediaToolsConfig()
VIDEO_CONFIG = VideoAnalysisConfig()
PYAV_CONFIG = PyAvConfig()
AUDIO_EXTRACTOR = FFmpegAudioProcessor(MEDIA_TOOLS)


@dataclass(frozen=True, slots=True)
class BenchInput:
    name: str
    path: Path
    content_type: VideoContentType
    info: VideoInfo
    video_index: int
    start_ms: int
    end_ms: int

    @property
    def range_ms(self) -> int:
        return self.end_ms - self.start_ms


@dataclass(frozen=True, slots=True)
class DecodeSample:
    input: str
    mode: str
    variant: str
    threads: int
    repeat: int
    wall_ms: float
    cpu_ms: float
    decoded_frames: int
    candidates: int
    range_ms: int


@dataclass(frozen=True, slots=True)
class SelectionDiff:
    """Сравнение выбранных кадров по тикам candidate interval."""

    base_selected: int
    other_selected: int
    only_base: int
    only_other: int
    reason_mismatch: int
    max_shift_ms: int

    @property
    def identical(self) -> bool:
        return not (self.only_base or self.only_other or self.reason_mismatch or self.max_shift_ms)

    def describe(self) -> str:
        return (
            f"selected {self.base_selected}/{self.other_selected}, only_base={self.only_base}, "
            f"only_other={self.only_other}, reason_mismatch={self.reason_mismatch}, max_shift={self.max_shift_ms}ms"
        )


@dataclass(frozen=True, slots=True)
class CorrectnessReport:
    input: str
    mode: str
    interval_ms: int
    base_decoded: int
    nonref_decoded: int
    base_candidates: int
    nonref_candidates: int
    matched_ticks: int
    missing_in_nonref: int
    extra_in_nonref: int
    drift_max_ms: int
    drift_mean_ms: float
    drift_nonzero: int
    signature_global_max: float
    signature_local_max: float
    signature_local_over_threshold: int
    selection: SelectionDiff


@dataclass(frozen=True, slots=True)
class StageSample:
    input: str
    mode: str
    variant: str
    repeat: int
    wall_ms: float
    frames_ms: float
    audio_ms: float
    cpu_ms: float
    child_cpu_ms: float
    decoded_frames: int
    candidates: int
    selected_frames: int
    frames_bytes: int
    selected: tuple[tuple[int, str], ...] = field(repr=False)


def percentile(values: Sequence[float], p: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    index = min(len(ordered) - 1, max(0, round((p / 100) * (len(ordered) - 1))))
    return ordered[index]


def _p50(values: Sequence[float]) -> float:
    return statistics.median(values) if values else 0.0


def _gain(base: float, variant: float) -> float:
    """Ускорение в процентах (положительное — вариант быстрее)."""
    return (base - variant) / base * 100 if base else 0.0


def _cpu_ms() -> float:
    times = _PROCESS.cpu_times()
    return (times.user + times.system) * 1000


def _nonref_applies(policy: SamplingPolicy) -> bool:
    return policy.candidate_interval_ms >= NONREF_MIN_INTERVAL_MS


class _ChildCpuSampler:
    """Сэмплирует CPU дочерних процессов (ffmpeg).

    На Windows psutil не отдаёт ``children_user``/``children_system``, поэтому CPU ffmpeg
    собирается опросом живых children; хвост последнего интервала опроса теряется (оценка снизу).
    """

    def __init__(self, *, interval_s: float = 0.02) -> None:
        self._interval_s = interval_s
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._seen: dict[tuple[int, float], float] = {}

    def __enter__(self) -> _ChildCpuSampler:
        self._seen.clear()
        self._stop.clear()
        self._thread = threading.Thread(target=self._run, name="bench-child-cpu", daemon=True)
        self._thread.start()
        return self

    def __exit__(self, *_exc: object) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=2)
            self._thread = None
        self._poll()

    def _run(self) -> None:
        while not self._stop.is_set():
            self._poll()
            self._stop.wait(self._interval_s)

    def _poll(self) -> None:
        try:
            children = _PROCESS.children(recursive=True)
        except psutil.Error:
            return
        for child in children:
            try:
                with child.oneshot():
                    key = (child.pid, child.create_time())
                    times = child.cpu_times()
            except psutil.Error:
                continue
            self._seen[key] = max(self._seen.get(key, 0.0), (times.user + times.system) * 1000)

    @property
    def cpu_ms(self) -> float:
        return sum(self._seen.values())


class _CountingContainer:
    """Прокси ``InputContainer``: считает реально декодированные кадры, остальное делегирует."""

    def __init__(self, container: Any, owner: _BenchDecoder) -> None:
        self._container = container
        self._owner = owner

    def decode(self, *args: Any, **kwargs: Any) -> Iterator[Any]:
        for frame in self._container.decode(*args, **kwargs):
            self._owner.decoded_frames += 1
            yield frame

    def __getattr__(self, name: str) -> Any:
        return getattr(self._container, name)


class _BenchDecoder(PyAvVideoDecoder):
    """Продуктовый декодер; ``skip_frame`` выставляется поверх продуктовой настройки codec context.

    Подсчёт кадров включён во всех вариантах, чтобы накладные расходы прокси были одинаковыми.
    """

    def __init__(self, config: PyAvConfig, *, skip_frame: str | None = None) -> None:
        super().__init__(config)
        self._skip_frame = skip_frame
        self.decoded_frames = 0

    def _open(self, stack: ExitStack, source: Path, stream_index: int) -> tuple[Any, Any]:
        container, stream = super()._open(stack, source, stream_index)
        if self._skip_frame is not None:
            stream.codec_context.skip_frame = self._skip_frame
        return _CountingContainer(container, self), stream


class _SelectionTracker:
    """Повторяет цикл отбора ``prepare_frames`` (budget + selector) без материализации PNG."""

    def __init__(self, policy: SamplingPolicy, *, start_ms: int, end_ms: int) -> None:
        self._budget = CoverageBudget(
            start_ms=start_ms,
            end_ms=end_ms,
            max_frames=policy.max_selected_frames,
            window_ms=DEFAULT_COVERAGE_WINDOW_MS,
        )
        self._select = _make_selector(policy)
        self.selected: list[tuple[int, str]] = []

    def consider(self, candidate: FrameCandidate) -> None:
        timestamp = candidate.timestamp_ms
        if not self._budget.can_select(timestamp):
            return
        if (reason := self._select(candidate, self._budget.needs_coverage(timestamp))) is None:
            return
        self._budget.record_selection(timestamp)
        self.selected.append((timestamp, reason))


def _plan(mode: VideoAnalysisMode, content_type: VideoContentType) -> tuple[VideoAnalysisSpec, VideoAnalysisExecution]:
    spec = VideoAnalysisSpec(mode=mode, content_type=content_type, transcription=TranscriptionSpec())
    execution = VideoAnalysisExecution(
        sampling=resolve_sampling_policy(spec),
        sampling_version=SAMPLING_VERSION,
        preparation_version=PREPARATION_VERSION,
        coverage_window_ms=DEFAULT_COVERAGE_WINDOW_MS,
    )
    return spec, execution


def _pyav_config(threads: int | None = None) -> PyAvConfig:
    if threads is None or threads == PYAV_CONFIG.decoder_threads:
        return PYAV_CONFIG
    return PYAV_CONFIG.model_copy(update={"decoder_threads": threads})


def _tick(timestamp_ms: int, *, start_ms: int, interval_ms: int) -> int:
    return (timestamp_ms - start_ms) // interval_ms


def _diff_selection(
    base: Sequence[tuple[int, str]],
    other: Sequence[tuple[int, str]],
    *,
    start_ms: int,
    interval_ms: int,
) -> SelectionDiff:
    by_base = {_tick(ts, start_ms=start_ms, interval_ms=interval_ms): (ts, reason) for ts, reason in base}
    by_other = {_tick(ts, start_ms=start_ms, interval_ms=interval_ms): (ts, reason) for ts, reason in other}
    common = by_base.keys() & by_other.keys()
    return SelectionDiff(
        base_selected=len(base),
        other_selected=len(other),
        only_base=len(by_base.keys() - by_other.keys()),
        only_other=len(by_other.keys() - by_base.keys()),
        reason_mismatch=sum(1 for tick in common if by_base[tick][1] != by_other[tick][1]),
        max_shift_ms=max((abs(by_base[tick][0] - by_other[tick][0]) for tick in common), default=0),
    )


# ---------------------------------------------------------------------------
# Входные данные
# ---------------------------------------------------------------------------


def _ensure_synthetic(seconds: int) -> Path:
    """1080p30 H.264 с B-frames (-bf 3, GOP 60) + AAC tone; кэшируется между запусками."""

    directory = Path(tempfile.gettempdir()) / "dio-media-bench"
    directory.mkdir(parents=True, exist_ok=True)
    target = directory / f"synthetic_1080p30_bf3_g60_{seconds}s.mp4"
    if target.is_file() and target.stat().st_size > 0:
        return target

    tmp = target.with_name(f".{target.stem}.{os.getpid()}.tmp.mp4")
    command = [
        MEDIA_TOOLS.ffmpeg.path,
        "-hide_banner",
        "-loglevel",
        "error",
        "-y",
        "-f",
        "lavfi",
        "-i",
        f"testsrc2=size=1920x1080:rate=30:duration={seconds}",
        "-f",
        "lavfi",
        "-i",
        f"sine=frequency=440:sample_rate=48000:duration={seconds}",
        "-map",
        "0:v",
        "-map",
        "1:a",
        "-c:v",
        "libx264",
        "-preset",
        "veryfast",
        "-bf",
        "3",
        "-g",
        "60",
        "-pix_fmt",
        "yuv420p",
        "-c:a",
        "aac",
        "-b:a",
        "128k",
        "-shortest",
        str(tmp),
    ]
    print(f"Generating synthetic clip ({seconds}s) -> {target}")
    subprocess.run(command, check=True)
    os.replace(tmp, target)
    return target


async def _probe_input(name: str, path: Path, content_type: VideoContentType, *, whole: bool) -> BenchInput:
    info = await FFprobeVideoProber(MEDIA_TOOLS).probe(path)
    start_ms = 0 if whole else round(START_SECONDS * 1000)
    if whole or RANGE_SECONDS <= 0:
        end_ms = info.duration_ms
    else:
        end_ms = min(info.duration_ms, start_ms + round(RANGE_SECONDS * 1000))
    if end_ms <= start_ms:
        raise SystemExit(f"{name}: empty range start={start_ms}ms end={end_ms}ms (duration={info.duration_ms}ms)")
    return BenchInput(
        name=name,
        path=path.resolve(),
        content_type=content_type,
        info=info,
        video_index=select_video_stream(info).index,
        start_ms=start_ms,
        end_ms=end_ms,
    )


async def _load_inputs(sources: Sequence[tuple[str, Path, VideoContentType, bool]]) -> list[BenchInput]:
    return [await _probe_input(name, path, content, whole=whole) for name, path, content, whole in sources]


def _warm_input(item: BenchInput) -> None:
    """Прогрев OS page cache и инициализации кодека, чтобы первый вариант не платил за холодный диск."""

    with item.path.open("rb") as file:
        while file.read(16 * 1024 * 1024):
            pass
    decoder = _BenchDecoder(PYAV_CONFIG)
    with decoder.candidates(
        item.path,
        stream_index=item.video_index,
        origin_us=item.info.origin_us,
        start_ms=item.start_ms,
        end_ms=min(item.end_ms, item.start_ms + 2_000),
        interval_ms=1_000,
        thumbnail_side=384,
    ) as candidates:
        for _candidate in candidates:
            pass


# ---------------------------------------------------------------------------
# Фаза 1: decode-only
# ---------------------------------------------------------------------------


def _decode_once(
    item: BenchInput,
    mode: VideoAnalysisMode,
    policy: SamplingPolicy,
    *,
    threads: int,
    skip_frame: str | None,
    repeat: int,
) -> DecodeSample:
    decoder = _BenchDecoder(_pyav_config(threads), skip_frame=skip_frame)
    count = 0
    gc.collect()
    cpu_started = _cpu_ms()
    started = time.perf_counter()
    with decoder.candidates(
        item.path,
        stream_index=item.video_index,
        origin_us=item.info.origin_us,
        start_ms=item.start_ms,
        end_ms=item.end_ms,
        interval_ms=policy.candidate_interval_ms,
        thumbnail_side=policy.thumbnail_side,
    ) as candidates:
        for _candidate in candidates:
            count += 1
    wall_ms = (time.perf_counter() - started) * 1000
    return DecodeSample(
        input=item.name,
        mode=mode.value,
        variant=NONREF.lower() if skip_frame else "baseline",
        threads=threads,
        repeat=repeat,
        wall_ms=wall_ms,
        cpu_ms=_cpu_ms() - cpu_started,
        decoded_frames=decoder.decoded_frames,
        candidates=count,
        range_ms=item.range_ms,
    )


def _decode_variants(mode: VideoAnalysisMode, policy: SamplingPolicy) -> list[tuple[int, str | None]]:
    default = PYAV_CONFIG.decoder_threads
    threads = [default]
    if mode == THREADS_MODE:
        threads.extend(value for value in DECODER_THREADS if value != default)
    skips: list[str | None] = [None, NONREF] if _nonref_applies(policy) else [None]
    return [(value, skip) for value in threads for skip in skips]


def _summarize_decode(samples: Sequence[DecodeSample]) -> str:
    wall = _p50([s.wall_ms for s in samples])
    cpu = _p50([s.cpu_ms for s in samples])
    decoded = samples[0].decoded_frames
    seconds = samples[0].range_ms / 1000
    return (
        f"wall={wall / 1000:7.2f}s  cpu={cpu / 1000:7.2f}s  cpu/wall={cpu / wall if wall else 0:4.2f}  "
        f"decoded={decoded:6d}  cands={samples[0].candidates:5d}  "
        f"fps={decoded / (wall / 1000) if wall else 0:7.1f}  xRT={seconds / (wall / 1000) if wall else 0:6.1f}"
    )


def run_decode_phase(inputs: Sequence[BenchInput]) -> list[DecodeSample]:
    print()
    print("Phase 1 — decode-only (PyAvVideoDecoder.candidates, no materialization), p50 over repeats")
    print(f"{'input':<10} {'mode':<9} {'variant':<8} {'thr':>3}  timing")
    print("-" * 120)

    all_samples: list[DecodeSample] = []
    for item in inputs:
        for mode in MODES:
            _, execution = _plan(mode, item.content_type)
            policy = execution.sampling
            variants = _decode_variants(mode, policy)
            collected: dict[tuple[int, str | None], list[DecodeSample]] = {variant: [] for variant in variants}
            for repeat in range(REPEAT):
                for threads, skip in variants:
                    sample = _decode_once(item, mode, policy, threads=threads, skip_frame=skip, repeat=repeat)
                    collected[(threads, skip)].append(sample)
            for (threads, skip), samples in collected.items():
                all_samples.extend(samples)
                variant = NONREF.lower() if skip else "baseline"
                print(f"{item.name:<10} {mode.value:<9} {variant:<8} {threads:>3}  {_summarize_decode(samples)}")
        print("-" * 120)
    return all_samples


# ---------------------------------------------------------------------------
# Фаза 2: корректность NONREF
# ---------------------------------------------------------------------------


def _check_correctness(item: BenchInput, mode: VideoAnalysisMode) -> CorrectnessReport:
    _, execution = _plan(mode, item.content_type)
    policy = execution.sampling
    interval = policy.candidate_interval_ms
    base_decoder = _BenchDecoder(PYAV_CONFIG)
    nonref_decoder = _BenchDecoder(PYAV_CONFIG, skip_frame=NONREF)
    base_tracker = _SelectionTracker(policy, start_ms=item.start_ms, end_ms=item.end_ms)
    nonref_tracker = _SelectionTracker(policy, start_ms=item.start_ms, end_ms=item.end_ms)

    kwargs: dict[str, Any] = {
        "stream_index": item.video_index,
        "origin_us": item.info.origin_us,
        "start_ms": item.start_ms,
        "end_ms": item.end_ms,
        "interval_ms": interval,
        "thumbnail_side": policy.thumbnail_side,
    }

    def tick(candidate: FrameCandidate | None) -> float:
        if candidate is None:
            return float("inf")
        return _tick(candidate.timestamp_ms, start_ms=item.start_ms, interval_ms=interval)

    drifts: list[int] = []
    global_scores: list[float] = []
    local_scores: list[float] = []
    missing, extra, base_count, nonref_count = 0, 0, 0, 0

    with (
        base_decoder.candidates(item.path, **kwargs) as base_iter,
        nonref_decoder.candidates(item.path, **kwargs) as nonref_iter,
    ):
        base_candidate = next(base_iter, None)
        nonref_candidate = next(nonref_iter, None)
        while base_candidate is not None or nonref_candidate is not None:
            base_tick, nonref_tick = tick(base_candidate), tick(nonref_candidate)
            if base_candidate is not None and nonref_candidate is not None and base_tick == nonref_tick:
                drifts.append(nonref_candidate.timestamp_ms - base_candidate.timestamp_ms)
                difference = pixel_mae.compare(
                    base_candidate.signature,
                    nonref_candidate.signature,
                    tile_size=policy.tile_size,
                )
                global_scores.append(difference.global_score)
                local_scores.append(difference.local_score)
                base_tracker.consider(base_candidate)
                nonref_tracker.consider(nonref_candidate)
                base_count += 1
                nonref_count += 1
                base_candidate, nonref_candidate = next(base_iter, None), next(nonref_iter, None)
            elif base_candidate is not None and base_tick < nonref_tick:
                missing += 1
                base_count += 1
                base_tracker.consider(base_candidate)
                base_candidate = next(base_iter, None)
            elif nonref_candidate is not None:
                extra += 1
                nonref_count += 1
                nonref_tracker.consider(nonref_candidate)
                nonref_candidate = next(nonref_iter, None)

    return CorrectnessReport(
        input=item.name,
        mode=mode.value,
        interval_ms=interval,
        base_decoded=base_decoder.decoded_frames,
        nonref_decoded=nonref_decoder.decoded_frames,
        base_candidates=base_count,
        nonref_candidates=nonref_count,
        matched_ticks=len(drifts),
        missing_in_nonref=missing,
        extra_in_nonref=extra,
        drift_max_ms=max((abs(value) for value in drifts), default=0),
        drift_mean_ms=statistics.fmean(abs(value) for value in drifts) if drifts else 0.0,
        drift_nonzero=sum(1 for value in drifts if value),
        signature_global_max=max(global_scores, default=0.0),
        signature_local_max=max(local_scores, default=0.0),
        signature_local_over_threshold=sum(1 for value in local_scores if value >= policy.local_change_threshold),
        selection=_diff_selection(
            base_tracker.selected,
            nonref_tracker.selected,
            start_ms=item.start_ms,
            interval_ms=interval,
        ),
    )


def run_correctness_phase(inputs: Sequence[BenchInput]) -> list[CorrectnessReport]:
    print()
    print("Phase 2 — NONREF correctness (lockstep baseline vs NONREF, real selector + CoverageBudget)")
    print("-" * 120)
    reports: list[CorrectnessReport] = []
    for item in inputs:
        for mode in MODES:
            _, execution = _plan(mode, item.content_type)
            if not _nonref_applies(execution.sampling):
                print(f"{item.name:<10} {mode.value:<9} skipped (interval < {NONREF_MIN_INTERVAL_MS}ms)")
                continue
            report = _check_correctness(item, mode)
            reports.append(report)
            skipped = 1 - report.nonref_decoded / report.base_decoded if report.base_decoded else 0.0
            print(
                f"{item.name:<10} {mode.value:<9} decoded {report.base_decoded}/{report.nonref_decoded} "
                f"(skipped {skipped * 100:4.1f}%)  cands {report.base_candidates}/{report.nonref_candidates}  "
                f"missing={report.missing_in_nonref} extra={report.extra_in_nonref}  "
                f"drift max={report.drift_max_ms}ms mean={report.drift_mean_ms:.1f}ms nonzero={report.drift_nonzero}"
            )
            print(
                f"{'':<20} signature Δ global_max={report.signature_global_max:.4f} "
                f"local_max={report.signature_local_max:.4f} over_local_thr={report.signature_local_over_threshold}  "
                f"selection: {report.selection.describe()}"
            )
    print("-" * 120)
    return reports


# ---------------------------------------------------------------------------
# Фаза 3: стадия подготовки (frames + audio)
# ---------------------------------------------------------------------------

_STAGE_VARIANTS: dict[str, tuple[bool, str | None]] = {
    "seq": (False, None),
    "conc": (True, None),
    "seq+nonref": (False, NONREF),
    "conc+nonref": (True, NONREF),
}


async def _stage_once(
    item: BenchInput,
    mode: VideoAnalysisMode,
    *,
    variant: str,
    repeat: int,
    executor: ThreadPoolExecutor,
) -> StageSample:
    concurrent, skip_frame = _STAGE_VARIANTS[variant]
    spec, execution = _plan(mode, item.content_type)
    processed = TimeRange(start_ms=item.start_ms, end_ms=item.end_ms)
    decoder = _BenchDecoder(PYAV_CONFIG, skip_frame=skip_frame)
    semaphore = asyncio.Semaphore(1)
    timings: dict[str, float] = {}

    async def run_frames(work: FramePreparationTask) -> LocalPreparedFrames:
        return await run_video_preparation(work, executor=executor, semaphore=semaphore)

    async def timed[T](name: str, awaitable: Awaitable[T]) -> T:
        started = time.perf_counter()
        try:
            return await awaitable
        finally:
            timings[name] = (time.perf_counter() - started) * 1000

    async with anyio.TemporaryDirectory(prefix="video-preparation-bench-") as directory:
        workspace = Path(directory)

        def frames() -> Awaitable[tuple[int | None, LocalPreparedFrames, tuple[Any, ...]]]:
            return _prepare_visual_frames(
                item.path,
                workspace,
                info=item.info,
                processed=processed,
                capabilities=("vision",),
                spec=spec,
                execution=execution,
                decoder=decoder,
                selector_factory=_make_selector,
                run_frames=run_frames,
                max_frames_bytes=VIDEO_CONFIG.max_frames_bytes,
                best_effort=False,
            )

        def audio() -> Awaitable[tuple[Any, tuple[Any, ...]]]:
            return _prepare_audio(
                item.path,
                workspace,
                job_id=uuid4(),
                generation_id=uuid4(),
                info=item.info,
                processed=processed,
                spec=spec,
                extractor=AUDIO_EXTRACTOR,
                max_audio_bytes=VIDEO_CONFIG.max_audio_bytes,
                best_effort=False,
            )

        gc.collect()
        cpu_started = _cpu_ms()
        with _ChildCpuSampler() as children:
            started = time.perf_counter()
            if concurrent:
                (_, local, _), (prepared_audio, _) = await asyncio.gather(
                    timed("frames", frames()),
                    timed("audio", audio()),
                )
            else:
                _, local, _ = await timed("frames", frames())
                prepared_audio, _ = await timed("audio", audio())
            wall_ms = (time.perf_counter() - started) * 1000
        cpu_ms = _cpu_ms() - cpu_started

    if prepared_audio is None:
        raise RuntimeError(f"{item.name}: audio was not prepared")

    return StageSample(
        input=item.name,
        mode=mode.value,
        variant=variant,
        repeat=repeat,
        wall_ms=wall_ms,
        frames_ms=timings["frames"],
        audio_ms=timings["audio"],
        cpu_ms=cpu_ms,
        child_cpu_ms=children.cpu_ms,
        decoded_frames=decoder.decoded_frames,
        candidates=local.candidates_count,
        selected_frames=len(local.frames),
        frames_bytes=local.total_bytes,
        selected=tuple((frame.timestamp_ms, frame.reason) for frame in local.frames),
    )


def _summarize_stage(samples: Sequence[StageSample]) -> str:
    wall = _p50([s.wall_ms for s in samples])
    return (
        f"wall={wall / 1000:7.2f}s  frames={_p50([s.frames_ms for s in samples]) / 1000:7.2f}s  "
        f"audio={_p50([s.audio_ms for s in samples]) / 1000:6.2f}s  "
        f"cpu(py)={_p50([s.cpu_ms for s in samples]) / 1000:7.2f}s  "
        f"cpu(ffmpeg)≈{_p50([s.child_cpu_ms for s in samples]) / 1000:6.2f}s  "
        f"decoded={samples[0].decoded_frames:6d}  cands={samples[0].candidates:5d}  "
        f"selected={samples[0].selected_frames:4d}  png={samples[0].frames_bytes / 1024**2:7.1f}MiB"
    )


async def run_stage_phase(inputs: Sequence[BenchInput]) -> list[StageSample]:
    print()
    print("Phase 3 — preparation stage (_prepare_visual_frames + _prepare_audio), p50 over repeats")
    print(f"{'input':<10} {'mode':<9} {'variant':<12} timing")
    print("-" * 150)

    all_samples: list[StageSample] = []
    executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="bench-video")
    try:
        for item in inputs:
            for mode in MODES:
                _, execution = _plan(mode, item.content_type)
                variants = [
                    name
                    for name, (_, skip) in _STAGE_VARIANTS.items()
                    if skip is None or _nonref_applies(execution.sampling)
                ]
                collected: dict[str, list[StageSample]] = {variant: [] for variant in variants}
                for repeat in range(REPEAT):
                    for variant in variants:
                        sample = await _stage_once(item, mode, variant=variant, repeat=repeat, executor=executor)
                        collected[variant].append(sample)
                for variant, samples in collected.items():
                    all_samples.extend(samples)
                    print(f"{item.name:<10} {mode.value:<9} {variant:<12} {_summarize_stage(samples)}")
            print("-" * 150)
    finally:
        executor.shutdown(wait=True, cancel_futures=False)
    return all_samples


# ---------------------------------------------------------------------------
# Verdict
# ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class VerdictRow:
    input: str
    mode: str
    decode_nonref_wall_gain: float | None
    decode_nonref_cpu_gain: float | None
    decode_nonref_skipped_frames: float | None
    stage_a_gain: float | None
    stage_a_ideal_gain: float | None
    stage_b_gain: float | None
    stage_ab_gain: float | None
    concurrency_selection_identical: bool | None
    nonref_stage_selection: SelectionDiff | None
    nonref_correctness: CorrectnessReport | None


def _fmt(value: float | None) -> str:
    return "   n/a" if value is None else f"{value:+5.1f}%"


def _decode_of(
    samples: Sequence[DecodeSample],
    item: BenchInput,
    mode: VideoAnalysisMode,
    variant: str,
) -> list[DecodeSample]:
    threads = PYAV_CONFIG.decoder_threads
    return [
        s
        for s in samples
        if s.input == item.name and s.mode == mode.value and s.variant == variant and s.threads == threads
    ]


def _stage_of(
    samples: Sequence[StageSample],
    item: BenchInput,
    mode: VideoAnalysisMode,
    variant: str,
) -> list[StageSample]:
    return [s for s in samples if s.input == item.name and s.mode == mode.value and s.variant == variant]


def _build_verdict(
    inputs: Sequence[BenchInput],
    decode: Sequence[DecodeSample],
    correctness: Sequence[CorrectnessReport],
    stage: Sequence[StageSample],
) -> list[VerdictRow]:
    rows: list[VerdictRow] = []
    for item in inputs:
        for mode in MODES:
            _, execution = _plan(mode, item.content_type)
            interval = execution.sampling.candidate_interval_ms

            base_decode = _decode_of(decode, item, mode, "baseline")
            nonref_decode = _decode_of(decode, item, mode, "nonref")
            wall_gain = cpu_gain = skipped = None
            if base_decode and nonref_decode:
                wall_gain = _gain(_p50([s.wall_ms for s in base_decode]), _p50([s.wall_ms for s in nonref_decode]))
                cpu_gain = _gain(_p50([s.cpu_ms for s in base_decode]), _p50([s.cpu_ms for s in nonref_decode]))
                skipped = _gain(base_decode[0].decoded_frames, nonref_decode[0].decoded_frames)

            seq, conc = _stage_of(stage, item, mode, "seq"), _stage_of(stage, item, mode, "conc")
            seq_nonref = _stage_of(stage, item, mode, "seq+nonref")
            conc_nonref = _stage_of(stage, item, mode, "conc+nonref")
            base_wall = _p50([s.wall_ms for s in seq]) if seq else 0.0
            a_gain = _gain(base_wall, _p50([s.wall_ms for s in conc])) if seq and conc else None
            ideal = None
            if seq:
                ideal_wall = max(_p50([s.frames_ms for s in seq]), _p50([s.audio_ms for s in seq]))
                ideal = _gain(base_wall, ideal_wall)
            b_gain = _gain(base_wall, _p50([s.wall_ms for s in seq_nonref])) if seq and seq_nonref else None
            ab_gain = _gain(base_wall, _p50([s.wall_ms for s in conc_nonref])) if seq and conc_nonref else None

            concurrency_identical = None
            if seq and conc:
                concurrency_identical = all(s.selected == seq[0].selected for s in (*seq, *conc))
            stage_selection = None
            if seq and seq_nonref:
                stage_selection = _diff_selection(
                    seq[0].selected,
                    seq_nonref[0].selected,
                    start_ms=item.start_ms,
                    interval_ms=interval,
                )

            report = next((r for r in correctness if r.input == item.name and r.mode == mode.value), None)
            rows.append(
                VerdictRow(
                    input=item.name,
                    mode=mode.value,
                    decode_nonref_wall_gain=wall_gain,
                    decode_nonref_cpu_gain=cpu_gain,
                    decode_nonref_skipped_frames=skipped,
                    stage_a_gain=a_gain,
                    stage_a_ideal_gain=ideal,
                    stage_b_gain=b_gain,
                    stage_ab_gain=ab_gain,
                    concurrency_selection_identical=concurrency_identical,
                    nonref_stage_selection=stage_selection,
                    nonref_correctness=report,
                )
            )
    return rows


def print_verdict(rows: Sequence[VerdictRow]) -> None:
    print()
    print("Verdict (gain = (base - variant) / base, positive is faster; stage base = sequential baseline):")
    print(
        f"  {'input':<10} {'mode':<9} {'decode nonref wall':>18} {'cpu':>7} {'skipped':>8}  "
        f"{'(a) conc':>8} {'ideal':>7} {'(b) nonref':>10} {'(a)+(b)':>8}"
    )
    for row in rows:
        print(
            f"  {row.input:<10} {row.mode:<9} {_fmt(row.decode_nonref_wall_gain):>18} "
            f"{_fmt(row.decode_nonref_cpu_gain):>7} {_fmt(row.decode_nonref_skipped_frames):>8}  "
            f"{_fmt(row.stage_a_gain):>8} {_fmt(row.stage_a_ideal_gain):>7} "
            f"{_fmt(row.stage_b_gain):>10} {_fmt(row.stage_ab_gain):>8}"
        )

    print()
    print("NONREF risk:")
    for row in rows:
        report, stage_selection = row.nonref_correctness, row.nonref_stage_selection
        if report is None and stage_selection is None:
            continue
        parts = [f"  {row.input:<10} {row.mode:<9}"]
        if report is not None:
            parts.append(
                f"drift max={report.drift_max_ms}ms, missing ticks={report.missing_in_nonref}, "
                f"tracker selection identical={report.selection.identical}"
            )
        if stage_selection is not None:
            parts.append(f"prepare_frames selection identical={stage_selection.identical}")
        print("  ".join(parts))
    for row in rows:
        if row.concurrency_selection_identical is False:
            print(f"  WARNING {row.input}/{row.mode}: concurrent run changed frame selection (unexpected)")

    a_gains = [row.stage_a_gain for row in rows if row.stage_a_gain is not None]
    b_rows = [row for row in rows if row.stage_b_gain is not None]
    ab_gains = [row.stage_ab_gain for row in rows if row.stage_ab_gain is not None]

    print()
    if a_gains:
        a_median = statistics.median(a_gains)
        if a_median >= 10:
            print(
                f"Recommendation (a): adopt concurrent frames+audio (median gain {a_median:+.1f}%); "
                "output is unchanged, only peak CPU per job grows (ffmpeg overlaps decoder)."
            )
        else:
            print(f"Recommendation (a): gain is small (median {a_median:+.1f}%) — audio is not on the critical path.")

    if b_rows:
        risky = [
            row
            for row in b_rows
            if (row.nonref_stage_selection is not None and not row.nonref_stage_selection.identical)
            or (row.nonref_correctness is not None and not row.nonref_correctness.selection.identical)
        ]
        b_median = statistics.median([row.stage_b_gain for row in b_rows if row.stage_b_gain is not None])
        if b_median < 10:
            print(
                f"Recommendation (b): NONREF gain is small (median {b_median:+.1f}%) — "
                "inputs without non-reference frames (screen-share, -bf 0) gain nothing; not worth the risk."
            )
        elif risky:
            names = ", ".join(f"{row.input}/{row.mode}" for row in risky)
            print(
                f"Recommendation (b): NONREF is faster (median {b_median:+.1f}%) but changes frame selection "
                f"({names}); adopt only with a sampling_version bump and accepted timestamp drift."
            )
        else:
            print(f"Recommendation (b): NONREF is faster (median {b_median:+.1f}%) with identical selection — adopt.")

    if ab_gains:
        best = max(ab_gains)
        verdict = "confirmed" if best >= 35 else "not confirmed"
        print(f"Claim 35-50% for (a)+(b): {verdict} (best {best:+.1f}%, median {statistics.median(ab_gains):+.1f}%).")


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------


def _sources() -> list[tuple[str, Path, VideoContentType, bool]]:
    sources: list[tuple[str, Path, VideoContentType, bool]] = []
    if SYNTHETIC_ENABLED:
        sources.append(("synthetic", _ensure_synthetic(SYNTHETIC_SECONDS), VideoContentType.GENERAL, True))
    if VIDEO_PATH:
        path = Path(VIDEO_PATH)
        if not path.is_file():
            raise SystemExit(f"BENCH_VIDEO not found: {path}")
        sources.append(("video", path, CONTENT_TYPE, False))
    if not sources:
        raise SystemExit("Nothing to measure: set BENCH_VIDEO or BENCH_SYNTHETIC=1")
    return sources


def _print_inputs(inputs: Sequence[BenchInput]) -> None:
    print("Inputs:")
    for item in inputs:
        video = next(stream for stream in item.info.video_streams if stream.index == item.video_index)
        fps = float(video.average_fps) if video.average_fps else 0.0
        print(
            f"  {item.name:<10} {video.codec} {video.width}x{video.height}@{fps:.2f}  "
            f"range=[{item.start_ms / 1000:.1f}s, {item.end_ms / 1000:.1f}s)  content={item.content_type.value}  "
            f"audio_streams={len(item.info.audio_streams)}  {item.path.name}"
        )
    print(
        f"PyAvConfig: decoder_threads={PYAV_CONFIG.decoder_threads} reformat_threads={PYAV_CONFIG.reformat_threads}  "
        f"ffmpeg threads={MEDIA_TOOLS.ffmpeg.threads}  modes={','.join(m.value for m in MODES)}  repeat={REPEAT}  "
        f"cpu_count={os.cpu_count()}"
    )


def main() -> None:
    inputs = asyncio.run(_load_inputs(_sources()))
    _print_inputs(inputs)
    for item in inputs:
        _warm_input(item)

    started = time.perf_counter()
    decode = run_decode_phase(inputs) if "decode" in PHASES else []
    correctness = run_correctness_phase(inputs) if "correctness" in PHASES else []
    stage = asyncio.run(run_stage_phase(inputs)) if "stage" in PHASES else []
    rows = _build_verdict(inputs, decode, correctness, stage)
    print_verdict(rows)
    print(f"\nTotal bench time: {time.perf_counter() - started:.0f}s")

    if OUT_PATH:
        path = Path(OUT_PATH)
        path.parent.mkdir(parents=True, exist_ok=True)
        payload: dict[str, Any] = {
            "repeat": REPEAT,
            "modes": [mode.value for mode in MODES],
            "phases": sorted(PHASES),
            "decoder_threads_default": PYAV_CONFIG.decoder_threads,
            "decoder_threads_sweep": list(DECODER_THREADS),
            "threads_mode": THREADS_MODE.value,
            "nonref_min_interval_ms": NONREF_MIN_INTERVAL_MS,
            "inputs": [
                {
                    "name": item.name,
                    "path": item.path.name,
                    "content_type": item.content_type.value,
                    "start_ms": item.start_ms,
                    "end_ms": item.end_ms,
                    "duration_ms": item.info.duration_ms,
                }
                for item in inputs
            ],
            "decode": [asdict(sample) for sample in decode],
            "correctness": [asdict(report) for report in correctness],
            "stage": [{k: v for k, v in asdict(sample).items() if k != "selected"} for sample in stage],
            "verdict": [asdict(row) for row in rows],
        }
        path.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")
        print(f"\nWrote JSON report to {path}")


if __name__ == "__main__":
    main()
