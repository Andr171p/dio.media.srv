"""Нагрузочные сценарии ``video_analysis`` на managed E2E стеке с HTTP-симулятором провайдеров.

Сценарии (``--scenario``):

- ``heartbeat`` - параллельные видео-задачи на одном video worker: heartbeat подготовки (интервал 10 с,
  timeout 30 с) не истекает при одновременном PyAV-декодировании, PNG-кодировании PyVips и загрузке кадров в S3;
- ``neighbor`` - длинные видео-задачи в фоне ухудшают p95 одиночных OCR/Vision задач не больше допустимого;
- ``soak`` - последовательные видео-задачи: RSS video и ocr-local workers выходит на плато;
- ``concurrency`` - одновременные видео-задачи не исчерпывают пул соединений SQLAlchemy,
  все ``inference_calls`` завершены.

Провал означает повтор подготовки из-за потерянного heartbeat, голодание общих очередей capability,
утечку нативной памяти (libavcodec, libvips, onnxruntime) или незакрытые inference calls под конкурентной нагрузкой.
Отчёты: ``tests/load/harness/reports/video-<scenario>-<stamp>.json`` и каталог с CSV RSS и копиями логов стека.
"""

from __future__ import annotations

from typing import Any

import argparse
import asyncio
import json
import math
import os
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
import traceback
from collections import Counter, defaultdict
from collections.abc import Awaitable, Callable, Sequence
from contextlib import suppress
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime
from itertools import pairwise
from pathlib import Path
from uuid import UUID, uuid4

import httpx
import psutil
from sqlalchemy import text
from temporalio.api.enums.v1 import EventType, PendingActivityState, TimeoutType
from temporalio.api.failure.v1 import Failure
from temporalio.client import Client
from temporalio.service import RPCError

from tests.e2e.harness.env import E2E_PROVIDER_API_KEY, SIMULATOR_PORT
from tests.e2e.harness.stack import DEFAULT_HOST, DEFAULT_PORT, LOG_DIR, ManagedStack, infra_available
from tests.e2e.helpers import inference_calls
from tests.load.harness.memory import MemorySampler
from tests.support.clients.eventually import eventually
from tests.support.clients.media import TERMINAL_JOB_STATUSES, MediaClient
from tests.support.clients.simulator import SimulatorAdmin
from tests.support.provider_simulator.scenarios import LatencyProfile, ProviderScenario
from tests.support.vision import build_vision_png

ROOT = Path(__file__).resolve().parents[3]
REPORT_DIR = ROOT / "tests" / "load" / "harness" / "reports"
VIDEO_CACHE_DIR = Path(tempfile.gettempdir()) / "dio-media-load-video"
MiB = 1024**2

API_APP = "tests.e2e.harness.app:app"
LOAD_API_APP = "tests.load.harness.managed_api:app"
STACK_PORTS = (DEFAULT_PORT, SIMULATOR_PORT)
ORPHAN_GRACE_S = 15.0

PREPARE_ACTIVITY = "media.video.prepare_plan"
HEARTBEAT_TIMEOUT_S = 30.0
QUEUED_THRESHOLD_S = 5.0

TRANSCRIPTION = {"profile": "fast", "language": "ru"}
VIDEO_OCR = {"mode": "fast", "languages": ["ru"]}
VIDEO_VISION = {"mode": "fast", "language": "ru"}
SINGLE_PARAMS = {
    "ocr": {"mode": "fast", "languages": ["en", "ru"]},
    "vision": {"mode": "fast", "language": "ru"},
}
SINGLE_POLL_S = 0.2
SINGLE_FAST_POLL_FOR_S = 5.0
SINGLE_SLOW_POLL_S = 1.0
VIDEO_POLL_S = 1.0

# Сцена равна минимальному интервалу отбора режима: каждый слот отбора даёт новый кадр.
SCENE_SECONDS = {"fast": 4, "balanced": 2, "accuracy": 1}
LOCAL_OCR_MODEL = {"OCR_FAST_MODEL__PROVIDER": "rapidocr", "OCR_FAST_MODEL__ID": "ppocrv5-eslav-mobile-r1"}

LOG_PATTERNS: dict[str, re.Pattern[str]] = {
    "heartbeat": re.compile(r"heartbeat", re.IGNORECASE),
    "pool_timeout": re.compile(
        r"QueuePool limit|sqlalchemy\.exc\.TimeoutError|too many clients|remaining connection slots"
    ),
    "timeout_error": re.compile(r"TimeoutError"),
    "activity_failed": re.compile(r"Completing activity as failed"),
    "traceback": re.compile(r"Traceback \(most recent call last\)"),
    # TMPRL1104: workflow task выполнялся дольше 5 с - workflow-код worker голодает по CPU/GIL.
    "slow_workflow_task": re.compile(r"TMPRL1104|Workflow task duration exceeded"),
    "workflow_task_not_found": re.compile(r"Workflow task not found"),
}


@dataclass(frozen=True, slots=True)
class ScenarioDefaults:
    """Размер сценария по плану.

    ``yandex_ocr_rps`` поднимает клиентский лимит Yandex OCR (по умолчанию 1 запрос/с на процесс), чтобы мерить
    очереди Temporal и слоты workers, а не квоту провайдера; ``None`` оставляет production-значение.
    """

    jobs: int
    mode: str
    video_seconds: int
    max_frames: int | None
    latency: str
    ocr: bool
    local_ocr: bool
    yandex_ocr_rps: float | None


DEFAULTS: dict[str, ScenarioDefaults] = {
    "heartbeat": ScenarioDefaults(4, "accuracy", 370, 360, "instant", ocr=False, local_ocr=False, yandex_ocr_rps=None),
    "neighbor": ScenarioDefaults(3, "accuracy", 370, 360, "normal", ocr=True, local_ocr=False, yandex_ocr_rps=20.0),
    "soak": ScenarioDefaults(30, "fast", 90, None, "instant", ocr=True, local_ocr=True, yandex_ocr_rps=None),
    "concurrency": ScenarioDefaults(
        5, "balanced", 240, None, "instant", ocr=True, local_ocr=False, yandex_ocr_rps=20.0
    ),
}


@dataclass(frozen=True, slots=True)
class Verdict:
    criterion: str
    passed: bool
    details: str


# --- Синтетическое видео ---------------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class VideoProfile:
    """1080p ``testsrc2`` с инверсией яркости каждые ``scene_s`` секунд и синусом 440 Гц в AAC-дорожке."""

    duration_s: int
    scene_s: int
    size: str = "1920x1080"
    fps: int = 25
    bitrate: str = "700k"

    @property
    def filename(self) -> str:
        return f"testsrc2-{self.size}-{self.fps}fps-{self.duration_s}s-scene{self.scene_s}s-{self.bitrate}.mp4"


def build_video(profile: VideoProfile) -> Path:
    """Базовое видео из кэша в ``%TEMP%``; ``MEDIA_LOAD_VIDEO`` подменяет его своей записью."""

    if source := os.getenv("MEDIA_LOAD_VIDEO"):
        return Path(source)

    target = VIDEO_CACHE_DIR / profile.filename
    if target.is_file():
        return target

    VIDEO_CACHE_DIR.mkdir(parents=True, exist_ok=True)
    partial = target.with_name(f"{target.stem}.{uuid4().hex}.partial.mp4")
    duration = str(profile.duration_s)
    print(f"Building synthetic video {target.name}", flush=True)
    subprocess.run(
        [
            "ffmpeg",
            "-y",
            "-hide_banner",
            "-loglevel",
            "error",
            "-f",
            "lavfi",
            "-i",
            f"testsrc2=s={profile.size}:r={profile.fps}:d={duration}",
            "-f",
            "lavfi",
            "-i",
            f"sine=frequency=440:sample_rate=16000:duration={duration}",
            "-vf",
            f"negate=enable='mod(floor(t/{profile.scene_s}),2)'",
            "-c:v",
            "libx264",
            "-preset",
            "veryfast",
            "-b:v",
            profile.bitrate,
            "-maxrate",
            profile.bitrate,
            "-bufsize",
            "2M",
            "-pix_fmt",
            "yuv420p",
            "-g",
            str(profile.fps),
            "-c:a",
            "aac",
            "-b:a",
            "32k",
            "-ac",
            "1",
            "-movflags",
            "+faststart",
            "-t",
            duration,
            str(partial),
        ],
        check=True,
        capture_output=True,
        timeout=3600,
    )
    partial.replace(target)
    return target


def unique_video_bytes(source: Path) -> bytes:
    """Remux без перекодирования с уникальным comment: новый asset при той же стоимости декодирования."""

    with tempfile.TemporaryDirectory() as workspace:
        output = Path(workspace) / "unique.mp4"
        subprocess.run(
            [
                "ffmpeg",
                "-hide_banner",
                "-loglevel",
                "error",
                "-i",
                str(source),
                "-map",
                "0",
                "-c",
                "copy",
                "-metadata",
                f"comment={uuid4()}",
                "-movflags",
                "+faststart",
                str(output),
            ],
            check=True,
            capture_output=True,
            timeout=300,
        )
        return output.read_bytes()


def video_params(args: argparse.Namespace) -> dict[str, Any]:
    params: dict[str, Any] = {
        "mode": args.mode,
        "ocr": VIDEO_OCR if args.ocr else None,
        "vision": VIDEO_VISION,
        "transcription": TRANSCRIPTION,
    }
    if (max_frames := args.max_frames) is not None:
        params["max_visual_frames"] = max_frames
    return params


# --- Стек и процессы -------------------------------------------------------------------------------------------


@dataclass
class LoadStack(ManagedStack):
    """ManagedStack, в котором ``overrides`` переживают ``apply_e2e_env`` во всех дочерних процессах."""

    overrides: dict[str, str] = field(default_factory=dict)

    def _child_env(self, *, otel_service: str | None = None) -> dict[str, str]:
        env = super()._child_env(otel_service=otel_service)
        env.update(self.overrides)
        env["MEDIA_LOAD_ENV_OVERRIDES"] = json.dumps(self.overrides)
        return env

    def _spawn(
        self,
        args: list[str],
        log_name: str,
        *,
        otel_service: str | None = None,
    ) -> subprocess.Popen[bytes]:
        args = [LOAD_API_APP if arg == API_APP else arg for arg in args]
        return super()._spawn(args, log_name, otel_service=otel_service)

    def log_names(self) -> list[str]:
        return list(self._process_names)


def stack_overrides(args: argparse.Namespace) -> dict[str, str]:
    overrides = {
        "PROCESSING_MAX_SOURCE_SIZE_BYTES": str(512 * MiB),
        "UPLOAD_MULTIPART_THRESHOLD_BYTES": str(1024 * MiB),
        "VIDEO_WORKER_MAX_CONCURRENT_PREPARATIONS": str(args.preparations),
    }
    if args.video_activities is not None:
        overrides["VIDEO_WORKER_MAX_CONCURRENT_ACTIVITIES"] = str(args.video_activities)
    if args.local_ocr:
        overrides.update(LOCAL_OCR_MODEL)
    if args.yandex_ocr_rps is not None:
        overrides["YANDEX_OCR_REQUESTS_PER_SECOND"] = str(args.yandex_ocr_rps)
    return overrides


@dataclass(frozen=True, slots=True)
class TrackedProcess:
    pid: int
    create_time: float
    cmdline: str


def snapshot_tree(stack: ManagedStack) -> dict[int, TrackedProcess]:
    """PID процессов стека и всех их потомков (venv launcher, ffmpeg) для последующей проверки сирот."""

    tracked: dict[int, TrackedProcess] = {}
    for _name, process in stack.processes_named(""):
        try:
            root = psutil.Process(process.pid)
            items = [root, *root.children(recursive=True)]
        except psutil.Error:
            continue
        for item in items:
            with suppress(psutil.Error):
                tracked[item.pid] = TrackedProcess(item.pid, item.create_time(), " ".join(item.cmdline())[:300])
    return tracked


def _port_busy(port: int) -> bool:
    try:
        with socket.create_connection((DEFAULT_HOST, port), timeout=0.5):
            return True
    except OSError:
        return False


def _alive(tracked: dict[int, TrackedProcess]) -> dict[int, psutil.Process]:
    alive: dict[int, psutil.Process] = {}
    for item in tracked.values():
        with suppress(psutil.Error):
            process = psutil.Process(item.pid)
            if process.create_time() == item.create_time and process.is_running():
                alive[item.pid] = process
    return alive


def reap_orphans(tracked: dict[int, TrackedProcess], *, grace_s: float = ORPHAN_GRACE_S) -> dict[str, Any]:
    """Добивает только процессы, порождённые стеком (сверка PID + create_time), и проверяет порты.

    Сиротой считается процесс, переживший ``grace_s`` после ``stack.stop()``, а не завершающийся в этот момент.
    """

    alive = _alive(tracked)
    _gone, survivors = psutil.wait_procs(list(alive.values()), timeout=grace_s)
    orphans: list[str] = []
    for process in survivors:
        orphans.append(f"pid={process.pid} {tracked[process.pid].cmdline}")
        with suppress(psutil.Error):
            process.kill()
            process.wait(timeout=10)
    return {
        "tracked_processes": len(tracked),
        "alive_right_after_stop": len(alive),
        "orphans_killed": orphans,
        "remaining": [tracked[pid].cmdline for pid in _alive(tracked)],
        "busy_ports": [port for port in STACK_PORTS if _port_busy(port)],
    }


def tree_memory_mb(pid: int) -> tuple[float, float] | None:
    """RSS и private bytes дерева процесса (MB).

    На Windows RSS - это working set, который ОС урезает у простаивающего процесса; private bytes
    (``vms`` в psutil, commit charge) не урезаются и показывают удержанную нативную память.
    """

    try:
        root = psutil.Process(pid)
        items = [root, *root.children(recursive=True)]
    except psutil.Error:
        return None
    rss, private = 0, 0
    for item in items:
        with suppress(psutil.Error):
            info = item.memory_info()
            rss += info.rss
            private += info.vms
    return round(rss / MiB, 1), round(private / MiB, 1)


def memory_snapshot(worker_pids: dict[str, int]) -> dict[str, dict[str, float | None]]:
    rss: dict[str, float | None] = {}
    private: dict[str, float | None] = {}
    for name, pid in worker_pids.items():
        memory = tree_memory_mb(pid)
        rss[name], private[name] = memory if memory is not None else (None, None)
    return {"rss_mb": rss, "private_mb": private}


class CpuSampler:
    """Загрузка CPU раз в секунду: дерево процесса каждого worker (% одного ядра) и система целиком (%).

    ``stack_total`` - сумма процессов стека в % одного ядра (дочерние процессы, запущенные после старта,
    например ffmpeg, не входят). ``external`` только наблюдается: VM Docker с Temporal, PostgreSQL и S3.
    """

    def __init__(
        self, worker_pids: dict[str, int], *, external: dict[str, int] | None = None, interval_s: float = 1.0
    ) -> None:
        self._worker_pids = worker_pids
        self._external = external or {}
        self._interval_s = interval_s
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._samples: list[tuple[float, dict[str, float]]] = []

    def start(self) -> None:
        self._thread = threading.Thread(target=self._run, name="cpu-sampler", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=5)

    def _run(self) -> None:
        trees: dict[str, list[psutil.Process]] = {}
        for name, pid in self._worker_pids.items():
            with suppress(psutil.Error):
                root = psutil.Process(pid)
                trees[name] = [root, *root.children(recursive=True)]
        external: dict[str, psutil.Process] = {}
        for name, pid in self._external.items():
            with suppress(psutil.Error):
                external[name] = psutil.Process(pid)
                external[name].cpu_percent(None)
        for process in (item for tree in trees.values() for item in tree):
            with suppress(psutil.Error):
                process.cpu_percent(None)
        psutil.cpu_percent(None)
        while not self._stop.wait(self._interval_s):
            sample = {"system": psutil.cpu_percent(None)}
            for name, tree in trees.items():
                total = 0.0
                for process in tree:
                    with suppress(psutil.Error):
                        total += process.cpu_percent(None)
                sample[name] = total
            sample["stack_total"] = sum(value for key, value in sample.items() if key != "system")
            for name, process in external.items():
                with suppress(psutil.Error):
                    sample[name] = process.cpu_percent(None)
            self._samples.append((time.time(), sample))

    def summary(self, start: float | None = None, end: float | None = None) -> dict[str, dict[str, float | None]]:
        window = [
            sample for at, sample in self._samples if (start is None or at >= start) and (end is None or at <= end)
        ]
        names = sorted({name for sample in window for name in sample})
        report: dict[str, dict[str, float | None]] = {}
        for name in names:
            values = [sample[name] for sample in window if name in sample]
            p95 = percentile(values, 0.95)
            report[name] = {
                "mean": round(sum(values) / len(values), 1) if values else None,
                "p95": round(p95, 1) if p95 is not None else None,
            }
        return report


def docker_vm_pids() -> dict[str, int]:
    """Процессы VM Docker Desktop (WSL2/Hyper-V): там Temporal, PostgreSQL и S3 compose-инфраструктуры."""

    pids: dict[str, int] = {}
    for process in psutil.process_iter(["name", "pid"]):
        name = (process.info["name"] or "").lower()
        if name.startswith("vmmem"):
            pids[f"docker-vm-{process.info['pid']}"] = process.info["pid"]
    return pids


# --- HTTP API --------------------------------------------------------------------------------------------------


@dataclass(slots=True)
class VideoJob:
    label: str
    asset_id: UUID
    job_id: UUID | None = None
    created_at: float | None = None
    finished_at: float | None = None
    status: str | None = None
    failure_code: str | None = None
    result: dict[str, Any] = field(default_factory=dict)

    @property
    def wall_s(self) -> float | None:
        if self.created_at is None or self.finished_at is None:
            return None
        return round(self.finished_at - self.created_at, 2)

    def to_report(self) -> dict[str, Any]:
        keys = ("selected_frames_count", "ocr_completed_count", "vision_completed_count", "failed_inferences_count")
        return {
            "label": self.label,
            "job_id": str(self.job_id),
            "status": self.status,
            "failure_code": self.failure_code,
            "wall_s": self.wall_s,
            "partial": self.result.get("partial"),
            "transcript": self.result.get("transcript_asset_id") is not None,
            **{key: self.result.get(key) for key in keys},
        }


async def upload_videos(media: MediaClient, source: Path, count: int, *, prefix: str) -> list[VideoJob]:
    """Загружает ``count`` уникальных копий видео и ждёт ``ready`` до старта измерений."""

    jobs: list[VideoJob] = []
    for index in range(count):
        content = await asyncio.to_thread(unique_video_bytes, source)
        asset = await media.upload_asset(content, filename=f"{prefix}-{index}.mp4", content_type="video/mp4")
        await media.wait_for_asset_ready(asset["id"], timeout=600.0)
        jobs.append(VideoJob(label=f"{prefix}-{index}", asset_id=asset["id"]))
    return jobs


async def create_video_job(media: MediaClient, job: VideoJob, params: dict[str, Any]) -> None:
    job.created_at = time.time()
    body = await media.create_processing_job(job.asset_id, operation="video_analysis", params=params)
    job.job_id = UUID(str(body["id"]))


async def wait_video_job(media: MediaClient, job: VideoJob, *, timeout: float) -> None:
    assert job.job_id is not None
    job_id = job.job_id
    try:
        body = await eventually(
            lambda: media.get_processing_job(job.asset_id, job_id),
            lambda body: body["status"] in TERMINAL_JOB_STATUSES,
            timeout=timeout,
            interval=VIDEO_POLL_S,
        )
    except TimeoutError:
        job.status = "timeout"
        return
    job.finished_at = time.time()
    job.status = body["status"]
    job.failure_code = body.get("failureCode")
    job.result = body.get("result") or {}


async def run_video_jobs(session: LoadSession, jobs: Sequence[VideoJob], params: dict[str, Any]) -> None:
    for job in jobs:
        await create_video_job(session.media, job, params)
    await asyncio.gather(*(wait_video_job(session.media, job, timeout=session.args.job_timeout) for job in jobs))


@dataclass(slots=True)
class SingleJob:
    operation: str
    job_id: UUID | None = None
    created_at: float | None = None
    finished_at: float | None = None
    status: str = "pending"
    error: str | None = None

    @property
    def latency_s(self) -> float | None:
        if self.created_at is None or self.finished_at is None:
            return None
        return self.finished_at - self.created_at


async def poll_with_backoff[T](
    read: Callable[[], Awaitable[T]],
    predicate: Callable[[T], bool],
    *,
    timeout: float,
) -> T:
    """Частый опрос в начале, затем редкий: сотни зависших задач не должны сами нагружать API опросом."""

    started = time.monotonic()
    async with asyncio.timeout(timeout):
        while True:
            value = await read()
            if predicate(value):
                return value
            elapsed = time.monotonic() - started
            await asyncio.sleep(SINGLE_POLL_S if elapsed < SINGLE_FAST_POLL_FOR_S else SINGLE_SLOW_POLL_S)


async def run_single_job(media: MediaClient, operation: str, png: bytes, records: list[SingleJob]) -> None:
    """Одиночная OCR/Vision задача; время считается от POST до наблюдаемого ``succeeded``, как в k6."""

    record = SingleJob(operation)
    records.append(record)
    stage = "upload"
    try:
        asset = await media.upload_asset(png, filename=f"{operation}-{uuid4()}.png", content_type="image/png")
        stage = "asset_ready"
        await poll_with_backoff(
            lambda: media.get_asset(asset["id"]),
            lambda body: body["status"] == "ready",
            timeout=120.0,
        )
        stage = "create_job"
        record.created_at = time.time()
        job = await media.create_processing_job(asset["id"], operation=operation, params=SINGLE_PARAMS[operation])
        record.job_id = UUID(str(job["id"]))
        stage = "job"
        body = await poll_with_backoff(
            lambda: media.get_processing_job(asset["id"], job["id"]),
            lambda body: body["status"] in TERMINAL_JOB_STATUSES,
            timeout=600.0,
        )
        record.finished_at = time.time()
        record.status = body["status"]
    except (AssertionError, TimeoutError, httpx.HTTPError) as error:
        record.status = "error"
        record.error = f"{stage}: {error!r}"[:300]


async def single_stream(
    media: MediaClient,
    records: list[SingleJob],
    *,
    rate: float,
    seconds: float,
    stop: asyncio.Event | None = None,
) -> None:
    """Постоянный поток одиночных задач (чередуя ocr/vision) с ``rate`` задач в секунду."""

    png = build_vision_png(640, 360)
    loop = asyncio.get_running_loop()
    started = loop.time()
    tasks: list[asyncio.Task[None]] = []
    while loop.time() - started < seconds and not (stop is not None and stop.is_set()):
        operation = "ocr" if len(tasks) % 2 == 0 else "vision"
        tasks.append(asyncio.create_task(run_single_job(media, operation, png, records)))
        await asyncio.sleep(max(0.0, started + len(tasks) / rate - loop.time()))
    await asyncio.gather(*tasks)


def percentile(values: Sequence[float], q: float) -> float | None:
    if not values:
        return None
    ordered = sorted(values)
    return ordered[max(1, math.ceil(q * len(ordered))) - 1]


def single_stats(records: Sequence[SingleJob]) -> dict[str, Any]:
    stats: dict[str, Any] = {}
    for operation in ("ocr", "vision", "all"):
        selected = [r for r in records if operation in {"all", r.operation}]
        latencies = [r.latency_s for r in selected if r.status == "succeeded" and r.latency_s is not None]
        p50, p95 = percentile(latencies, 0.5), percentile(latencies, 0.95)
        stats[operation] = {
            "n": len(selected),
            "succeeded": len(latencies),
            "not_succeeded": [r.status for r in selected if r.status != "succeeded"][:10],
            "p50_s": round(p50, 3) if p50 is not None else None,
            "p95_s": round(p95, 3) if p95 is not None else None,
            "max_s": round(max(latencies), 3) if latencies else None,
        }
    return stats


# --- Temporal --------------------------------------------------------------------------------------------------


async def connect_temporal() -> Client:
    from src.infra.temporal.config import TemporalConfig

    config = TemporalConfig()
    return await Client.connect(config.address, namespace=config.namespace)


def _workflow_id(job_id: UUID) -> str:
    from src.infra.temporal.dispatch import processing_workflow_id

    return processing_workflow_id(job_id)


def _ts(value: Any) -> datetime:
    return value.ToDatetime().replace(tzinfo=UTC)


def _failure_kind(failure: Failure) -> str:
    if failure.HasField("timeout_failure_info"):
        return TimeoutType.Name(failure.timeout_failure_info.timeout_type)
    return failure.message[:200]


@dataclass(slots=True)
class ActivityRun:
    """Активность из истории workflow; промежуточные попытки видны только через ``attempt`` и ``last_failure``."""

    activity_type: str
    task_queue: str
    scheduled_at: datetime
    started_at: datetime | None = None
    closed_at: datetime | None = None
    outcome: str = "pending"
    attempt: int = 1
    retried_after: str | None = None
    timeout_type: str | None = None


@dataclass(slots=True)
class WorkflowHistory:
    """Сводка истории workflow: activities, границы выполнения и ожидание workflow tasks (часы сервера)."""

    runs: list[ActivityRun]
    started_at: datetime | None = None
    closed_at: datetime | None = None
    workflow_task_waits_s: list[float] = field(default_factory=list)
    event_count: int = 0

    @property
    def duration_s(self) -> float | None:
        if self.started_at is None or self.closed_at is None:
            return None
        return (self.closed_at - self.started_at).total_seconds()


async def fetch_activity_runs(temporal: Client, job_id: UUID) -> tuple[list[ActivityRun], datetime | None]:
    history = await fetch_workflow_history(temporal, job_id)
    return history.runs, history.closed_at


async def fetch_workflow_history(temporal: Client, job_id: UUID) -> WorkflowHistory:
    history = await temporal.get_workflow_handle(_workflow_id(job_id)).fetch_history()
    runs: dict[int, ActivityRun] = {}
    summary = WorkflowHistory(runs=[], event_count=len(history.events))
    workflow_tasks: dict[int, datetime] = {}
    closing = {
        EventType.EVENT_TYPE_WORKFLOW_EXECUTION_COMPLETED,
        EventType.EVENT_TYPE_WORKFLOW_EXECUTION_FAILED,
        EventType.EVENT_TYPE_WORKFLOW_EXECUTION_CANCELED,
        EventType.EVENT_TYPE_WORKFLOW_EXECUTION_TIMED_OUT,
        EventType.EVENT_TYPE_WORKFLOW_EXECUTION_TERMINATED,
    }
    for event in history.events:
        timestamp = _ts(event.event_time)
        match event.event_type:
            case EventType.EVENT_TYPE_WORKFLOW_EXECUTION_STARTED:
                summary.started_at = timestamp
            case EventType.EVENT_TYPE_WORKFLOW_TASK_SCHEDULED:
                workflow_tasks[event.event_id] = timestamp
            case EventType.EVENT_TYPE_WORKFLOW_TASK_STARTED:
                scheduled = workflow_tasks.get(event.workflow_task_started_event_attributes.scheduled_event_id)
                if scheduled is not None:
                    summary.workflow_task_waits_s.append((timestamp - scheduled).total_seconds())
            case EventType.EVENT_TYPE_ACTIVITY_TASK_SCHEDULED:
                attrs = event.activity_task_scheduled_event_attributes
                runs[event.event_id] = ActivityRun(attrs.activity_type.name, attrs.task_queue.name, timestamp)
            case EventType.EVENT_TYPE_ACTIVITY_TASK_STARTED:
                started = event.activity_task_started_event_attributes
                run = runs[started.scheduled_event_id]
                run.started_at, run.attempt = timestamp, started.attempt
                if started.HasField("last_failure"):
                    run.retried_after = _failure_kind(started.last_failure)
            case EventType.EVENT_TYPE_ACTIVITY_TASK_COMPLETED:
                run = runs[event.activity_task_completed_event_attributes.scheduled_event_id]
                run.closed_at, run.outcome = timestamp, "completed"
            case EventType.EVENT_TYPE_ACTIVITY_TASK_FAILED:
                run = runs[event.activity_task_failed_event_attributes.scheduled_event_id]
                run.closed_at, run.outcome = timestamp, "failed"
            case EventType.EVENT_TYPE_ACTIVITY_TASK_TIMED_OUT:
                timed_out = event.activity_task_timed_out_event_attributes
                run = runs[timed_out.scheduled_event_id]
                run.closed_at, run.outcome = timestamp, "timed_out"
                run.timeout_type = _failure_kind(timed_out.failure)
            case EventType.EVENT_TYPE_ACTIVITY_TASK_CANCELED:
                run = runs[event.activity_task_canceled_event_attributes.scheduled_event_id]
                run.closed_at, run.outcome = timestamp, "canceled"
            case event_type if event_type in closing:
                summary.closed_at = timestamp
    summary.runs = list(runs.values())
    return summary


def prepare_run(runs: Sequence[ActivityRun]) -> ActivityRun | None:
    return next((run for run in reversed(runs) if run.activity_type == PREPARE_ACTIVITY), None)


def prepare_stats(run: ActivityRun | None) -> dict[str, Any]:
    if run is None:
        return {"found": False}
    queue_wait = (run.started_at - run.scheduled_at).total_seconds() if run.started_at else None
    duration = (run.closed_at - run.started_at).total_seconds() if run.started_at and run.closed_at else None
    return {
        "found": True,
        "outcome": run.outcome,
        "attempt": run.attempt,
        "retried_after": run.retried_after,
        "timeout_type": run.timeout_type,
        "queue_wait_s": round(queue_wait, 2) if queue_wait is not None else None,
        "duration_s": round(duration, 2) if duration is not None else None,
    }


def timeout_findings(runs: Sequence[ActivityRun]) -> list[str]:
    findings: list[str] = []
    for run in runs:
        if run.timeout_type is not None:
            findings.append(f"{run.activity_type}: timed out ({run.timeout_type})")
        if run.attempt > 1:
            findings.append(f"{run.activity_type}: attempt {run.attempt} after {run.retried_after}")
    return findings


def activity_breakdown(runs: Sequence[ActivityRun]) -> dict[str, dict[str, Any]]:
    """Число активностей, суммарная очередь и выполнение по типу (секунды по часам сервера Temporal)."""

    breakdown: dict[str, dict[str, Any]] = defaultdict(lambda: {"count": 0, "queue_s_max": 0.0, "run_s_max": 0.0})
    for run in runs:
        item = breakdown[run.activity_type]
        item["count"] += 1
        if run.started_at is not None:
            item["queue_s_max"] = round(
                max(item["queue_s_max"], (run.started_at - run.scheduled_at).total_seconds()), 2
            )
            if run.closed_at is not None:
                item["run_s_max"] = round(max(item["run_s_max"], (run.closed_at - run.started_at).total_seconds()), 2)
    return dict(breakdown)


async def single_activity_breakdown(
    temporal: Client,
    records: Sequence[SingleJob],
    *,
    limit: int = 40,
) -> dict[str, dict[str, Any]]:
    """Где одиночная задача проводит время: activities (очередь/выполнение), workflow tasks и вне workflow.

    ``outside_workflow`` = время клиента от POST до ``succeeded`` минус длительность workflow: доставка события
    outbox relay до старта workflow и видимость итогового статуса в API.
    """

    queue: dict[str, list[float]] = defaultdict(list)
    work: dict[str, list[float]] = defaultdict(list)
    workflow: dict[str, list[float]] = defaultdict(list)
    sample: list[SingleJob] = []
    for operation in SINGLE_PARAMS:
        candidates = [record for record in records if record.job_id is not None and record.operation == operation]
        sample += candidates[:: max(1, len(candidates) // (limit // len(SINGLE_PARAMS)))][: limit // len(SINGLE_PARAMS)]
    for record in sample:
        assert record.job_id is not None
        with suppress(RPCError):
            history = await fetch_workflow_history(temporal, record.job_id)
            for run in history.runs:
                if run.started_at is None or run.closed_at is None:
                    continue
                queue[run.activity_type].append((run.started_at - run.scheduled_at).total_seconds())
                work[run.activity_type].append((run.closed_at - run.started_at).total_seconds())
            if (duration := history.duration_s) is not None and record.latency_s is not None:
                workflow["duration_s"].append(duration)
                workflow["outside_workflow_s"].append(record.latency_s - duration)
                workflow["workflow_task_wait_sum_s"].append(sum(history.workflow_task_waits_s))
                workflow["workflow_task_wait_max_s"].append(max(history.workflow_task_waits_s, default=0.0))

    def _round(value: float | None) -> float | None:
        return round(value, 3) if value is not None else None

    breakdown: dict[str, dict[str, Any]] = {
        activity: {
            "n": len(queue[activity]),
            "queue_p50_s": _round(percentile(queue[activity], 0.5)),
            "queue_p95_s": _round(percentile(queue[activity], 0.95)),
            "run_p50_s": _round(percentile(work[activity], 0.5)),
            "run_p95_s": _round(percentile(work[activity], 0.95)),
        }
        for activity in sorted(queue)
    }
    breakdown["workflow"] = {
        f"{metric}_{label}": _round(percentile(values, q))
        for metric, values in workflow.items()
        for label, q in (("p50", 0.5), ("p95", 0.95))
    }
    return breakdown


class HeartbeatWatcher:
    """Опрашивает ``describe`` и собирает серверные отметки старта и heartbeat активной подготовки.

    Интервалы считаются только между серверными отметками, поэтому расхождение часов Docker VM и хоста не влияет.
    Дополнительно фиксирует локальное время, когда подготовка исчезла из pending activities (начало fan-out).
    """

    def __init__(self, temporal: Client, job_ids: Sequence[UUID], *, interval_s: float = 1.0) -> None:
        self._temporal = temporal
        self._job_ids = tuple(job_ids)
        self._interval_s = interval_s
        self._marks: dict[UUID, set[datetime]] = defaultdict(set)
        self._seen: set[UUID] = set()
        self.prepared_at: dict[UUID, float] = {}
        self.polls = 0

    async def run(self, stop: asyncio.Event) -> None:
        while not stop.is_set():
            for job_id in self._job_ids:
                with suppress(RPCError):
                    await self._poll(job_id)
            self.polls += 1
            with suppress(TimeoutError):
                await asyncio.wait_for(stop.wait(), self._interval_s)

    async def _poll(self, job_id: UUID) -> None:
        description = await self._temporal.get_workflow_handle(_workflow_id(job_id)).describe()
        pending = [
            activity
            for activity in description.raw_description.pending_activities
            if activity.activity_type.name == PREPARE_ACTIVITY
        ]
        if not pending:
            if job_id in self._seen and job_id not in self.prepared_at:
                self.prepared_at[job_id] = time.time()
            return
        self._seen.add(job_id)
        for activity in pending:
            if activity.state != PendingActivityState.PENDING_ACTIVITY_STATE_STARTED:
                continue
            if activity.HasField("last_started_time"):
                self._marks[job_id].add(_ts(activity.last_started_time))
            if activity.HasField("last_heartbeat_time"):
                self._marks[job_id].add(_ts(activity.last_heartbeat_time))

    def heartbeats(self, job_id: UUID) -> int:
        return len(self._marks[job_id])

    def max_gap_s(self, job_id: UUID, closed_at: datetime | None) -> float | None:
        points = sorted(self._marks[job_id] | ({closed_at} if closed_at is not None else set()))
        gaps = [(after - before).total_seconds() for before, after in pairwise(points)]
        return round(max(gaps), 2) if gaps else None


# --- PostgreSQL ------------------------------------------------------------------------------------------------


def pool_settings() -> dict[str, Any]:
    from ddf.infra.database.sqlalchemy import PostgresConfig

    config = PostgresConfig()
    return {
        "pool_size": config.pool_resize,
        "max_overflow": config.max_overflow,
        "pool_timeout_s": config.pool_timeout,
        "source": "ddf PostgresConfig (POSTGRES_POOL_RESIZE / POSTGRES_MAX_OVERFLOW / POSTGRES_POOL_TIMEOUT), "
        "src/infra/database/connection.py::create_database",
    }


class PgConnectionSampler:
    """Пиковое число соединений базы приложения по ``pg_stat_activity``."""

    QUERY = text(
        "SELECT count(*), "
        "count(*) FILTER (WHERE state = 'active'), "
        "count(*) FILTER (WHERE state = 'idle in transaction') "
        "FROM pg_stat_activity WHERE datname = current_database()"
    )

    def __init__(self, *, interval_s: float = 0.5) -> None:
        self._interval_s = interval_s

    async def run(self, stop: asyncio.Event) -> dict[str, int]:
        from ddf.infra.database.sqlalchemy import PostgresConfig

        from src.infra.database.connection import create_database

        engine, _ = create_database(PostgresConfig())
        peaks = {"samples": 0, "total": 0, "active": 0, "idle_in_transaction": 0, "max_connections": 0}
        try:
            async with engine.connect() as connection:
                peaks["max_connections"] = int((await connection.execute(text("SHOW max_connections"))).scalar_one())
                await connection.commit()
                while not stop.is_set():
                    total, active, idle_tx = (await connection.execute(self.QUERY)).one()
                    # Снимок pg_stat_activity фиксируется на транзакцию.
                    await connection.commit()
                    peaks["samples"] += 1
                    peaks["total"] = max(peaks["total"], total)
                    peaks["active"] = max(peaks["active"], active)
                    peaks["idle_in_transaction"] = max(peaks["idle_in_transaction"], idle_tx)
                    with suppress(TimeoutError):
                        await asyncio.wait_for(stop.wait(), self._interval_s)
        finally:
            await engine.dispose()
        return peaks


async def inference_call_stats(job_ids: Sequence[UUID]) -> dict[str, Any]:
    by_status: Counter[str] = Counter()
    unfinished: list[str] = []
    total = 0
    for job_id in job_ids:
        for call in await inference_calls(job_id):
            total += 1
            by_status[call["status"]] += 1
            if call["status"] not in {"succeeded", "failed"} or call["finished_at"] is None:
                unfinished.append(f"{job_id}:{call['step']}:{call['status']}")
    return {
        "total": total,
        "by_status": dict(by_status),
        "unfinished": unfinished[:20],
        "unfinished_count": len(unfinished),
    }


# --- Сценарии --------------------------------------------------------------------------------------------------


@dataclass(slots=True)
class LoadSession:
    args: argparse.Namespace
    stack: LoadStack
    media: MediaClient
    temporal: Client
    source: Path
    worker_pids: dict[str, int]
    cpu: CpuSampler


async def job_report(session: LoadSession, job: VideoJob) -> dict[str, Any]:
    if job.job_id is None:
        return job.to_report()
    runs, _closed = await fetch_activity_runs(session.temporal, job.job_id)
    return {**job.to_report(), "prepare": prepare_stats(prepare_run(runs)), "activities": activity_breakdown(runs)}


def _all_succeeded(jobs: Sequence[VideoJob]) -> Verdict:
    statuses = Counter(job.status for job in jobs)
    return Verdict("все видео-задачи succeeded", statuses.get("succeeded", 0) == len(jobs), str(dict(statuses)))


async def scenario_heartbeat(session: LoadSession) -> tuple[dict[str, Any], list[Verdict]]:
    args = session.args
    jobs = await upload_videos(session.media, session.source, args.jobs, prefix="heartbeat")
    params = video_params(args)

    stop = asyncio.Event()
    for job in jobs:
        await create_video_job(session.media, job, params)
    watcher = HeartbeatWatcher(session.temporal, [job.job_id for job in jobs if job.job_id])
    watch = asyncio.create_task(watcher.run(stop))
    await asyncio.gather(*(wait_video_job(session.media, job, timeout=args.job_timeout) for job in jobs))
    stop.set()
    await watch

    rows: list[dict[str, Any]] = []
    findings: list[str] = []
    gaps: list[float] = []
    for job in jobs:
        assert job.job_id is not None
        runs, _closed = await fetch_activity_runs(session.temporal, job.job_id)
        prepare = prepare_run(runs)
        gap = watcher.max_gap_s(job.job_id, prepare.closed_at if prepare else None)
        if gap is not None:
            gaps.append(gap)
        findings += [f"{job.label}: {item}" for item in timeout_findings(runs)]
        rows.append(
            {
                **job.to_report(),
                "prepare": prepare_stats(prepare),
                "heartbeat_marks": watcher.heartbeats(job.job_id),
                "max_heartbeat_gap_s": gap,
                "activities": activity_breakdown(runs),
            }
        )

    queued = [row["label"] for row in rows if (row["prepare"].get("queue_wait_s") or 0) > QUEUED_THRESHOLD_S]
    prepare_attempts_ok = all(row["prepare"].get("attempt") == 1 for row in rows)
    max_gap = max(gaps, default=None)
    verdicts = [
        _all_succeeded(jobs),
        Verdict(
            "нет heartbeat/timeout повторов activities в истории Temporal (prepare attempt == 1)",
            not findings and prepare_attempts_ok,
            "; ".join(findings) or "ActivityTaskTimedOut и attempt > 1 не найдены",
        ),
        Verdict(
            f"max серверный интервал heartbeat подготовки < {HEARTBEAT_TIMEOUT_S:.0f} с",
            max_gap is not None and max_gap < HEARTBEAT_TIMEOUT_S,
            f"max_gap={max_gap} с по {len(gaps)} задачам, опросов describe={watcher.polls}",
        ),
    ]
    report = {
        "jobs": rows,
        "queued_prepare_jobs": queued,
        "max_heartbeat_gap_s": max_gap,
        "describe_polls": watcher.polls,
    }
    return report, verdicts


async def scenario_neighbor(session: LoadSession) -> tuple[dict[str, Any], list[Verdict]]:
    args = session.args
    videos = await upload_videos(session.media, session.source, args.jobs, prefix="neighbor")
    params = video_params(args)

    warmup: list[SingleJob] = []
    baseline: list[SingleJob] = []
    loaded: list[SingleJob] = []
    print(f"Warm-up singles {args.warmup_seconds}s", flush=True)
    await single_stream(session.media, warmup, rate=args.single_rate, seconds=args.warmup_seconds)
    print(f"Baseline singles {args.single_seconds}s @ {args.single_rate}/s", flush=True)
    baseline_started = time.time()
    await single_stream(session.media, baseline, rate=args.single_rate, seconds=args.single_seconds)
    baseline_ended = time.time()

    print(f"Video load: {len(videos)} jobs + singles @ {args.single_rate}/s", flush=True)
    stop = asyncio.Event()
    video_started = time.time()
    for job in videos:
        await create_video_job(session.media, job, params)
    watcher = HeartbeatWatcher(session.temporal, [job.job_id for job in videos if job.job_id])
    watch = asyncio.create_task(watcher.run(stop))
    stream = asyncio.create_task(
        single_stream(session.media, loaded, rate=args.single_rate, seconds=args.job_timeout, stop=stop)
    )
    await asyncio.gather(*(wait_video_job(session.media, job, timeout=args.job_timeout) for job in videos))
    stop.set()
    await asyncio.gather(watch, stream)

    fanout_start = min(watcher.prepared_at.values(), default=None)
    fanout_end = max((job.finished_at for job in videos if job.finished_at), default=None)
    in_window = [
        record
        for record in loaded
        if fanout_start is not None
        and fanout_end is not None
        and record.created_at is not None
        and fanout_start <= record.created_at <= fanout_end
    ]
    stats = {
        "baseline": single_stats(baseline),
        "under_video_load": single_stats(loaded),
        "during_fanout": single_stats(in_window),
    }
    breakdowns: dict[str, Any] = {}
    for job in videos:
        assert job.job_id is not None
        history = await fetch_workflow_history(session.temporal, job.job_id)
        waits = history.workflow_task_waits_s
        breakdowns[job.label] = {
            "prepare": prepare_stats(prepare_run(history.runs)),
            "activities": activity_breakdown(history.runs),
            "history_events": history.event_count,
            "workflow_tasks": len(waits),
            "workflow_task_wait_max_s": round(max(waits, default=0.0), 2),
        }

    measured = stats["during_fanout"] if in_window else stats["under_video_load"]
    base_p95 = stats["baseline"]["all"]["p95_s"]
    load_p95 = measured["all"]["p95_s"]
    ratio = round(load_p95 / base_p95, 2) if base_p95 and load_p95 else None
    singles = [*baseline, *loaded]
    failed_singles = [record.status for record in singles if record.status != "succeeded"]
    verdicts = [
        _all_succeeded(videos),
        Verdict(
            "все одиночные OCR/Vision задачи succeeded",
            not failed_singles,
            f"{len(singles) - len(failed_singles)}/{len(singles)} succeeded",
        ),
        Verdict(
            f"p95 одиночных задач под видео-нагрузкой <= {args.max_degradation}x baseline",
            ratio is not None and ratio <= args.max_degradation,
            f"baseline p95={base_p95} с, под нагрузкой p95={load_p95} с "
            f"({'окно fan-out' if in_window else 'весь период'}, n={measured['all']['n']}), ratio={ratio}",
        ),
    ]
    report = {
        "latency_profile": args.latency,
        "videos": [{**job.to_report(), **breakdowns.get(job.label, {})} for job in videos],
        "singles": stats,
        "singles_activities": {
            "baseline": await single_activity_breakdown(session.temporal, baseline),
            "during_fanout": await single_activity_breakdown(session.temporal, in_window or loaded),
        },
        "fanout_window_s": round(fanout_end - fanout_start, 1) if fanout_start and fanout_end else None,
        "p95_ratio": ratio,
        "singles_errors": Counter(
            (record.error or record.status or "unknown")[:160] for record in singles if record.status != "succeeded"
        ).most_common(10),
        "cpu_percent": {
            "baseline": session.cpu.summary(baseline_started, baseline_ended),
            "during_fanout": session.cpu.summary(fanout_start, fanout_end) if fanout_start else None,
        },
        # Секунды от создания первой видео-задачи: подготовка, fan-out и хвост очереди одиночных задач.
        "singles_timeline": [
            {
                "operation": record.operation,
                "job_id": str(record.job_id),
                "created_s": round(record.created_at - video_started, 1),
                "latency_s": round(record.latency_s, 2) if record.latency_s is not None else None,
            }
            for record in loaded
            if record.created_at is not None
        ],
        "prepared_s": sorted(round(value - video_started, 1) for value in watcher.prepared_at.values()),
        "videos_finished_s": sorted(round(job.finished_at - video_started, 1) for job in videos if job.finished_at),
    }
    return report, verdicts


async def scenario_soak(session: LoadSession) -> tuple[dict[str, Any], list[Verdict]]:
    args = session.args
    params = video_params(args)
    started = time.perf_counter()
    boundaries: list[dict[str, Any]] = [{"job": 0, "elapsed_s": 0.0, **memory_snapshot(session.worker_pids)}]
    jobs: list[VideoJob] = []
    rows: list[dict[str, Any]] = []
    for index in range(args.jobs):
        (job,) = await upload_videos(session.media, session.source, 1, prefix=f"soak-{index:03d}")
        jobs.append(job)
        await run_video_jobs(session, [job], params)
        memory = memory_snapshot(session.worker_pids)
        boundaries.append(
            {"job": index + 1, "elapsed_s": round(time.perf_counter() - started, 1), "status": job.status, **memory}
        )
        rows.append(await job_report(session, job))
        print(
            f"soak job {index + 1}/{args.jobs} {job.status} wall={job.wall_s}s "
            f"frames={job.result.get('selected_frames_count')} "
            f"video rss/private={memory['rss_mb'].get('workers-video')}/{memory['private_mb'].get('workers-video')}MB "
            f"ocr-local rss/private={memory['rss_mb'].get('workers-ocr-local')}/"
            f"{memory['private_mb'].get('workers-ocr-local')}MB",
            flush=True,
        )

    reference = args.plateau_from if args.jobs > args.plateau_from else max(1, args.jobs // 2)
    growth: dict[str, dict[str, float | None]] = {"rss_mb": {}, "private_mb": {}}
    for metric, values in growth.items():
        for name in session.worker_pids:
            before = boundaries[reference][metric].get(name)
            after = boundaries[-1][metric].get(name)
            values[name] = round((after - before) / before * 100, 2) if before and after else None

    verdicts = [_all_succeeded(jobs)]
    for name in ("workers-video", "workers-ocr-local"):
        for metric, label in (("rss_mb", "RSS (working set)"), ("private_mb", "private bytes")):
            value = growth[metric].get(name)
            verdicts.append(
                Verdict(
                    f"{label} {name}: рост между job {reference} и job {args.jobs} < {args.max_growth_pct}%",
                    value is not None and value < args.max_growth_pct,
                    f"{boundaries[reference][metric].get(name)} -> {boundaries[-1][metric].get(name)} MB ({value}%)",
                )
            )
    report = {
        "local_ocr": args.local_ocr,
        "jobs": rows,
        "memory_boundaries": boundaries,
        "plateau_reference_job": reference,
        "memory_growth_pct": growth,
        "soak_runtime_s": round(time.perf_counter() - started, 1),
    }
    return report, verdicts


async def scenario_concurrency(session: LoadSession) -> tuple[dict[str, Any], list[Verdict]]:
    args = session.args
    jobs = await upload_videos(session.media, session.source, args.jobs, prefix="concurrency")
    params = video_params(args)

    stop = asyncio.Event()
    sampler = asyncio.create_task(PgConnectionSampler().run(stop))
    await run_video_jobs(session, jobs, params)
    stop.set()
    connections = await sampler

    calls = await inference_call_stats([job.job_id for job in jobs if job.job_id])
    frames = sum(job.result.get("selected_frames_count") or 0 for job in jobs)
    verdicts = [
        _all_succeeded(jobs),
        Verdict(
            "все inference_calls терминальны (succeeded/failed) и имеют finished_at",
            calls["total"] > 0 and calls["unfinished_count"] == 0,
            f"total={calls['total']} by_status={calls['by_status']} unfinished={calls['unfinished_count']}",
        ),
    ]
    report = {
        "jobs": [await job_report(session, job) for job in jobs],
        "inference_calls": calls,
        "pg_connections_peak": connections,
        "pool_settings": pool_settings(),
        # Кадры PNG + response.json на каждый inference call + аудио и манифест на задачу.
        "s3_puts_estimate": frames + calls["total"] + 2 * len(jobs),
    }
    return report, verdicts


SCENARIOS: dict[str, Callable[[LoadSession], Awaitable[tuple[dict[str, Any], list[Verdict]]]]] = {
    "heartbeat": scenario_heartbeat,
    "neighbor": scenario_neighbor,
    "soak": scenario_soak,
    "concurrency": scenario_concurrency,
}


async def run_scenario(
    args: argparse.Namespace,
    stack: LoadStack,
    source: Path,
    worker_pids: dict[str, int],
    cpu: CpuSampler,
) -> tuple[dict[str, Any], list[Verdict]]:
    simulator = SimulatorAdmin(stack.simulator_url, api_key=E2E_PROVIDER_API_KEY)
    await simulator.reset()
    await simulator.set_scenario(ProviderScenario.SUCCESS, latency=LatencyProfile(args.latency))
    temporal = await connect_temporal()
    async with httpx.AsyncClient(base_url=stack.base_url, timeout=300.0) as client:
        session = LoadSession(
            args=args,
            stack=stack,
            media=MediaClient(client, headers=stack.headers),
            temporal=temporal,
            source=source,
            worker_pids=worker_pids,
            cpu=cpu,
        )
        report, verdicts = await SCENARIOS[args.scenario](session)
    counters = await simulator.counters()
    counters.pop("last_vision_request", None)
    report["simulator"] = counters
    return report, verdicts


# --- Логи и итоговый отчёт -------------------------------------------------------------------------------------


def scan_logs(directory: Path, names: Sequence[str]) -> dict[str, dict[str, Any]]:
    findings: dict[str, dict[str, Any]] = {}
    for name in names:
        path = directory / name
        if not path.is_file():
            continue
        counts = dict.fromkeys(LOG_PATTERNS, 0)
        samples: dict[str, list[str]] = defaultdict(list)
        with path.open(encoding="utf-8", errors="replace") as handle:
            for line in handle:
                for key, pattern in LOG_PATTERNS.items():
                    if pattern.search(line):
                        counts[key] += 1
                        if len(samples[key]) < 3:
                            samples[key].append(line.strip()[:300])
        findings[name] = {"counts": counts, "samples": dict(samples)}
    return findings


def log_verdicts(scenario: str, logs: dict[str, dict[str, Any]]) -> list[Verdict]:
    def total(key: str, *, only: str = "") -> int:
        return sum(item["counts"][key] for name, item in logs.items() if only in name)

    verdicts: list[Verdict] = []
    if scenario == "heartbeat":
        heartbeat, failed = total("heartbeat", only="workers-video"), total("activity_failed", only="workers-video")
        verdicts.append(
            Verdict(
                "лог video worker без heartbeat-ошибок и проваленных activities",
                heartbeat == 0 and failed == 0,
                f"heartbeat-строк={heartbeat}, 'Completing activity as failed'={failed}",
            )
        )
    if scenario == "concurrency":
        pool = total("pool_timeout")
        verdicts.append(
            Verdict(
                "нет SQLAlchemy pool TimeoutError / исчерпания соединений в логах API и workers",
                pool == 0,
                f"совпадений={pool}, TimeoutError (любые)={total('timeout_error')}",
            )
        )
    return verdicts


def memory_report(samplers: dict[str, MemorySampler], directory: Path) -> dict[str, Any]:
    report: dict[str, Any] = {}
    for name, sampler in samplers.items():
        sampler.stop()
        sampler.write_csv(directory / f"memory-{name}.csv")
        report[name] = {key: round(value, 1) for key, value in sampler.summary().items()}
    return report


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--scenario", choices=tuple(SCENARIOS), required=True)
    parser.add_argument("--jobs", type=int, help="Число видео-задач (по умолчанию из плана сценария)")
    parser.add_argument("--mode", choices=tuple(SCENE_SECONDS), help="Режим video_analysis")
    parser.add_argument("--video-seconds", type=int, help="Длительность синтетического видео")
    parser.add_argument("--max-frames", type=int, help="max_visual_frames; 0 - не передавать")
    parser.add_argument("--latency", choices=[profile.value for profile in LatencyProfile])
    parser.add_argument("--ocr", action=argparse.BooleanOptionalAction, default=None, help="OCR в видео-задачах")
    parser.add_argument("--local-ocr", action=argparse.BooleanOptionalAction, default=None, help="OCR fast = RapidOCR")
    parser.add_argument("--yandex-ocr-rps", type=float, help="YANDEX_OCR_REQUESTS_PER_SECOND; 0 - production default")
    parser.add_argument("--preparations", type=int, default=2, help="VIDEO_WORKER_MAX_CONCURRENT_PREPARATIONS")
    parser.add_argument("--video-activities", type=int, help="VIDEO_WORKER_MAX_CONCURRENT_ACTIVITIES")
    parser.add_argument("--job-timeout", type=float, default=3600.0)
    parser.add_argument("--single-rate", type=float, default=2.0, help="neighbor: одиночных задач в секунду")
    parser.add_argument("--single-seconds", type=float, default=120.0, help="neighbor: длительность baseline")
    parser.add_argument("--warmup-seconds", type=float, default=10.0, help="neighbor: прогрев без учёта")
    parser.add_argument("--max-degradation", type=float, default=2.5, help="neighbor: допустимый рост p95")
    parser.add_argument("--plateau-from", type=int, default=10, help="soak: опорная задача для роста RSS")
    parser.add_argument("--max-growth-pct", type=float, default=5.0, help="soak: допустимый рост RSS, %%")
    args = parser.parse_args()

    defaults = DEFAULTS[args.scenario]
    args.jobs = args.jobs or defaults.jobs
    args.mode = args.mode or defaults.mode
    args.video_seconds = args.video_seconds or defaults.video_seconds
    args.max_frames = defaults.max_frames if args.max_frames is None else (args.max_frames or None)
    args.latency = args.latency or defaults.latency
    args.ocr = defaults.ocr if args.ocr is None else args.ocr
    args.local_ocr = defaults.local_ocr if args.local_ocr is None else args.local_ocr
    if args.yandex_ocr_rps is None:
        args.yandex_ocr_rps = defaults.yandex_ocr_rps
    args.yandex_ocr_rps = args.yandex_ocr_rps or None
    return args


def main() -> int:
    args = parse_args()
    if shutil.which("ffmpeg") is None:
        print("ffmpeg not found on PATH", file=sys.stderr)
        return 2
    if not infra_available():
        print("Compose infra not reachable", file=sys.stderr)
        return 2
    busy = [port for port in STACK_PORTS if _port_busy(port)]
    if busy:
        print(f"Stack ports already in use: {busy}", file=sys.stderr)
        return 2

    profile = VideoProfile(duration_s=args.video_seconds, scene_s=SCENE_SECONDS[args.mode])
    source = build_video(profile)
    os.environ["MEDIA_E2E_VIDEO_REPLICAS"] = "1"

    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    run_dir = REPORT_DIR / f"video-{args.scenario}-{stamp}"
    run_dir.mkdir(parents=True, exist_ok=True)
    overrides = stack_overrides(args)
    stack = LoadStack(base_url=f"http://{DEFAULT_HOST}:{DEFAULT_PORT}", overrides=overrides)
    report: dict[str, Any] = {
        "scenario": args.scenario,
        "args": vars(args),
        "video": {**asdict(profile), "path": source.name, "size_mb": round(source.stat().st_size / MiB, 1)},
        "video_params": video_params(args),
        "stack_overrides": overrides,
    }
    verdicts: list[Verdict] = []
    samplers: dict[str, MemorySampler] = {}
    cpu: CpuSampler | None = None
    tracked: dict[int, TrackedProcess] = {}
    log_names: list[str] = []
    started = time.perf_counter()
    try:
        print(f"Starting ManagedStack ({args.scenario})", flush=True)
        stack.start()
        tracked = snapshot_tree(stack)
        worker_pids = {
            name.removesuffix(".log"): process.pid for name, process in stack.processes_named("workers-") if process.pid
        }
        for name, pid in worker_pids.items():
            samplers[name] = MemorySampler(pid, interval_s=1.0)
            samplers[name].start()
        cpu = CpuSampler(
            {name.removesuffix(".log"): process.pid for name, process in stack.processes_named("") if process.pid},
            external=docker_vm_pids(),
        )
        cpu.start()
        body, verdicts = asyncio.run(run_scenario(args, stack, source, worker_pids, cpu))
        report.update(body)
        report.setdefault("cpu_percent", cpu.summary())
        report["logical_cpus"] = psutil.cpu_count()
    except Exception as error:
        traceback.print_exc()
        report["error"] = repr(error)
        verdicts.append(Verdict("сценарий выполнен без исключений", False, repr(error)[:500]))
    finally:
        if cpu is not None:
            cpu.stop()
        tracked.update(snapshot_tree(stack))
        log_names = stack.log_names()
        stack.stop()
        report["cleanup"] = reap_orphans(tracked)

    report["runtime_s"] = round(time.perf_counter() - started, 1)
    report["memory"] = memory_report(samplers, run_dir)
    for name in log_names:
        with suppress(OSError):
            shutil.copy2(LOG_DIR / name, run_dir / name)
    report["logs"] = scan_logs(run_dir, log_names)
    verdicts += log_verdicts(args.scenario, report["logs"])
    cleanup = report["cleanup"]
    verdicts.append(
        Verdict(
            "стек остановлен: порты свободны, процессов стека не осталось",
            not cleanup["busy_ports"] and not cleanup["remaining"],
            f"busy_ports={cleanup['busy_ports']}, живы сразу после stop={cleanup['alive_right_after_stop']}, "
            f"добито сирот после {ORPHAN_GRACE_S:.0f} с={len(cleanup['orphans_killed'])}, "
            f"осталось={len(cleanup['remaining'])}",
        )
    )
    report["verdicts"] = [asdict(verdict) for verdict in verdicts]
    report_path = REPORT_DIR / f"video-{args.scenario}-{stamp}.json"
    report_path.write_text(json.dumps(report, indent=2, ensure_ascii=False, default=str), encoding="utf-8")

    print(f"\n=== {args.scenario}: runtime {report['runtime_s']} s ===", flush=True)
    for verdict in verdicts:
        print(f"{'PASS' if verdict.passed else 'FAIL'}: {verdict.criterion} - {verdict.details}", flush=True)
    print(f"Report: {report_path}\nArtifacts: {run_dir}", flush=True)
    return 0 if all(verdict.passed for verdict in verdicts) else 1


if __name__ == "__main__":
    raise SystemExit(main())
