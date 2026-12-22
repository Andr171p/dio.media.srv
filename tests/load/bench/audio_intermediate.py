"""Бенч H5: формат промежуточного аудио в S3 (WAV vs FLAC vs Opus).

Video analysis извлекает синхронизированное аудио 16 kHz mono PCM s16le WAV
(``build_synchronized_audio_cmd``) и кладёт его в S3 как ``prepared/.../audio.wav``.
Ветка транскрипции скачивает файл, нормализует его (``FFmpegAudioProcessor.normalize``),
прогоняет Silero VAD и режет чанки (``FFmpegAudioProcessor.extract``, фильтр ``atrim``).

Что измеряется для каждой длительности входа:
    extract   — source -> ffmpeg -> wav / flac / opus (команда продукта, меняется только кодек);
    transcode — wav -> flac / opus (если оставить извлечение в WAV и сжимать после);
    decode    — intermediate -> normalized.wav (команда ``normalize`` продукта, 16 kHz mono);
    chunks    — нарезка чанков по плану ``plan_audio_chunks``: продуктовый ``atrim`` vs input ``-ss``
                (замеряется выборка чанков, итог экстраполируется на все чанки);
    fidelity  — FLAC bit-exact против PCM из WAV, Opus — SNR и (BENCH_VAD=1) расхождение Silero VAD;
    projection — размер и время передачи (upload + download) для 30 мин / 1 ч / 2 ч.

CPU — user+kernel время дочернего ffmpeg (Windows: GetProcessTimes, POSIX: RUSAGE_CHILDREN).
MB — десятичные мегабайты (10^6 байт): 2 ч 16 kHz mono s16le = 230.4 MB.

Запуск:
    uv run --group test --group onnx python tests/load/bench/audio_intermediate.py

PowerShell (реальное видео + проекция «2 часа» через зацикливание исходника):
    $env:BENCH_VIDEO="D:\\media\\meeting.mp4"; $env:BENCH_DURATIONS="5,30,120"; $env:BENCH_VAD="1"
    uv run --group test --group onnx python tests/load/bench/audio_intermediate.py

Переменные окружения (опционально):
    BENCH_VIDEO            — любой медиафайл с аудио; без него синтезируется speech-like сигнал
    BENCH_SYNTH_MINUTES    — длина синтетического исходника, дальше он зацикливается (default 5)
    BENCH_DURATIONS        — CSV длительностей входа в минутах (default 5,30); длиннее исходника — loop
    BENCH_DURATION_MINUTES — дополнительная длительность (например 120 для проекции «2 часа»)
    BENCH_REPEAT           — повторов на точку (default 3)
    BENCH_WARMUP           — прогрев (default 1)
    BENCH_FLAC_LEVELS      — CSV compression_level FLAC (default 0,5)
    BENCH_OPUS_BITRATES    — CSV битрейтов Opus (default 24k,32k)
    BENCH_OPUS_APPLICATION — audio | voip | lowdelay (default audio)
    BENCH_OPUS_COMPLEXITY  — libopus complexity 0..10 (default не задан = 10, самый дорогой по CPU)
    BENCH_CHUNKS           — 1/0, замер нарезки чанков (default 1)
    BENCH_CHUNK_SAMPLES    — сколько чанков замерять, равномерно с первым и последним (default 3)
    BENCH_CHUNK_REPEAT     — повторов на чанк (default 1)
    BENCH_CHUNK_VARIANTS   — CSV вариантов для нарезки (default wav + первый flac + первый opus)
    BENCH_VAD              — 1 — сравнить Silero VAD на PCM из WAV vs lossy (default 0)
    BENCH_VAD_MINUTES      — сколько минут аудио прогонять через VAD (default 15)
    BENCH_NET_MBPS         — пропускная способность S3 в MB/s для проекции (default 100)
    BENCH_WORKDIR          — рабочий каталог (default временный, удаляется; с ним файлы сохраняются)
    BENCH_OUT              — путь к JSON-отчёту (default отсутствует)
    SILERO_VAD_MODEL_PATH  — ONNX Silero VAD (default tests/resources/models/silero_vad.onnx)
    MEDIA_TOOLS_* / FFMPEG_* — настройки ffmpeg продукта (``MediaToolsConfig``, threads по умолчанию 1)
"""

from __future__ import annotations

from typing import Any

import contextlib
import json
import math
import os
import shutil
import statistics
import subprocess
import sys
import tempfile
import time
import wave
from collections.abc import Iterator, Sequence
from dataclasses import asdict, dataclass
from io import BytesIO
from pathlib import Path
from subprocess import DEVNULL, PIPE

ROOT = Path(__file__).resolve().parents[3]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import numpy as np

from src.application.audio.config import AudioChunkingConfig
from src.application.audio.dtos import AudioChunk
from src.application.audio.planner import plan_audio_chunks
from src.application.audio.synchronization import SYNCHRONIZED_SAMPLE_RATE, AudioSlice
from src.infra.ffmpeg.audio.processor import FFmpegAudioProcessor
from src.infra.ffmpeg.audio.synchronization import build_synchronized_audio_cmd
from src.infra.ffmpeg.config import MediaToolsConfig
from src.infra.ffmpeg.utils import ms_to_seconds


def _csv(name: str, default: str) -> tuple[str, ...]:
    return tuple(value.strip() for value in os.getenv(name, default).split(",") if value.strip())


DURATIONS = tuple(
    sorted({float(value) for value in (*_csv("BENCH_DURATIONS", "5,30"), *_csv("BENCH_DURATION_MINUTES", ""))})
)
REPEAT = max(1, int(os.getenv("BENCH_REPEAT", "3")))
WARMUP = max(0, int(os.getenv("BENCH_WARMUP", "1")))
FLAC_LEVELS = tuple(int(value) for value in _csv("BENCH_FLAC_LEVELS", "0,5"))
OPUS_BITRATES = _csv("BENCH_OPUS_BITRATES", "24k,32k")
OPUS_APPLICATION = os.getenv("BENCH_OPUS_APPLICATION", "audio")
OPUS_COMPLEXITY = os.getenv("BENCH_OPUS_COMPLEXITY")
CHUNKS_ENABLED = os.getenv("BENCH_CHUNKS", "1") == "1"
CHUNK_SAMPLES = max(1, int(os.getenv("BENCH_CHUNK_SAMPLES", "3")))
CHUNK_REPEAT = max(1, int(os.getenv("BENCH_CHUNK_REPEAT", "1")))
CHUNK_VARIANTS = _csv("BENCH_CHUNK_VARIANTS", "")
VAD_ENABLED = os.getenv("BENCH_VAD", "0") == "1"
VAD_MINUTES = float(os.getenv("BENCH_VAD_MINUTES", "15"))
NET_MBPS = float(os.getenv("BENCH_NET_MBPS", "100"))
SYNTH_MINUTES = float(os.getenv("BENCH_SYNTH_MINUTES", "5"))
VIDEO = os.getenv("BENCH_VIDEO")
WORKDIR = os.getenv("BENCH_WORKDIR")
OUT_PATH = os.getenv("BENCH_OUT")
VAD_MODEL = Path(os.getenv("SILERO_VAD_MODEL_PATH", str(ROOT / "tests" / "resources" / "models" / "silero_vad.onnx")))

PROJECTION_MINUTES = (30, 60, 120)
MB = 1_000_000
RATE = SYNCHRONIZED_SAMPLE_RATE

_CONFIG = MediaToolsConfig()
_PROCESSOR = FFmpegAudioProcessor(_CONFIG)
_THREADS = str(_CONFIG.ffmpeg.threads)
_SYNC_TAIL = ["-c:a", "pcm_s16le", "-threads", _THREADS, "-f", "wav"]

# Speech-like сигнал: гармоники с плавающим F0, слоговая модуляция ~4 Hz и паузы.
_SYNTH_EXPR = (
    "0.25*gt(sin(2*PI*0.07*t)+0.6*sin(2*PI*0.31*t)+0.2,0)*(0.55+0.45*sin(2*PI*4*t))"
    "*(sin(2*PI*140*t-40*cos(PI*t))+0.5*sin(4*PI*140*t-80*cos(PI*t))+0.25*sin(6*PI*140*t-120*cos(PI*t)))"
)


@dataclass(frozen=True, slots=True)
class Variant:
    name: str
    suffix: str
    codec_args: tuple[str, ...]
    lossless: bool


@dataclass(frozen=True, slots=True)
class MediaInput:
    path: Path
    stream_index: int
    origin_us: int
    duration_s: float


@dataclass(frozen=True, slots=True)
class Cost:
    wall_s: float
    cpu_s: float


@dataclass(frozen=True, slots=True)
class Sample:
    stage: str
    variant: str
    minutes: float
    wall_p50_s: float
    wall_p95_s: float
    cpu_p50_s: float
    cpu_p95_s: float
    output_bytes: int
    wall_s: tuple[float, ...]
    cpu_s: tuple[float, ...]


@dataclass(frozen=True, slots=True)
class Fidelity:
    minutes: float
    variant: str
    path: str
    ref_samples: int
    test_samples: int
    bit_exact: bool
    lag_samples: int
    snr_db: float | None


@dataclass(frozen=True, slots=True)
class ChunkResult:
    minutes: float
    variant: str
    mode: str
    chunks_total: int
    sampled: tuple[int, ...]
    wall_s: tuple[float, ...]
    cpu_s: tuple[float, ...]
    est_total_wall_s: float
    est_total_cpu_s: float
    exact_vs_wav: bool | None
    max_duration_delta_ms: float
    output_rate: int


@dataclass(frozen=True, slots=True)
class VadRun:
    segments_ms: tuple[tuple[int, int], ...]
    boundaries_ms: tuple[int, ...]
    elapsed_s: float


@dataclass(frozen=True, slots=True)
class VadOutcome:
    minutes: float
    variant: str
    processed_minutes: float
    ref_segments: int
    test_segments: int
    speech_iou: float
    edge_drift_ms_p50: float | None
    edge_drift_ms_p95: float | None
    edge_drift_ms_max: float | None
    ref_boundaries: int
    test_boundaries: int
    boundary_drift_ms_p50: float | None
    boundary_drift_ms_p95: float | None
    boundary_drift_ms_max: float | None
    plan_chunks_ref: int
    plan_chunks_test: int
    plan_max_shift_ms: int | None
    ref_vad_s: float
    test_vad_s: float


def percentile(values: Sequence[float], p: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    index = min(len(ordered) - 1, max(0, round((p / 100) * (len(ordered) - 1))))
    return ordered[index]


def build_variants() -> tuple[Variant, ...]:
    # Без явного s16 ffmpeg согласует с энкодером s32 (FLAC пишется 24-bit, крупнее WAV) или flt (Opus),
    # а stereo->mono downmix в float идёт без нормализации и даёт +3 dB относительно s16 WAV-пути.
    variants = [Variant("wav", ".wav", ("-c:a", "pcm_s16le", "-f", "wav"), lossless=True)]
    variants.extend(
        Variant(
            f"flac{level}",
            ".flac",
            ("-c:a", "flac", "-sample_fmt", "s16", "-compression_level", str(level), "-f", "flac"),
            lossless=True,
        )
        for level in FLAC_LEVELS
    )
    variants.extend(
        Variant(
            f"opus{bitrate}",
            ".opus",
            (
                "-c:a",
                "libopus",
                "-sample_fmt",
                "s16",
                "-b:a",
                bitrate,
                "-vbr",
                "on",
                "-application",
                OPUS_APPLICATION,
                *(("-compression_level", OPUS_COMPLEXITY) if OPUS_COMPLEXITY else ()),
                "-f",
                "ogg",
            ),
            lossless=False,
        )
        for bitrate in OPUS_BITRATES
    )
    return tuple(variants)


# --- ffmpeg -----------------------------------------------------------------------------------------------------


def _windows_process_cpu_s(handle: int) -> float:
    import ctypes
    from ctypes import wintypes

    creation, exited, kernel, user = (wintypes.FILETIME() for _ in range(4))
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    ok = kernel32.GetProcessTimes(
        wintypes.HANDLE(handle),
        ctypes.byref(creation),
        ctypes.byref(exited),
        ctypes.byref(kernel),
        ctypes.byref(user),
    )
    if not ok:
        return math.nan
    return sum(((value.dwHighDateTime << 32) | value.dwLowDateTime) / 10_000_000 for value in (kernel, user))


def run_ffmpeg(cmd: Sequence[str]) -> Cost:
    """Запускает процесс и возвращает wall и CPU (user+kernel) дочернего процесса."""
    if sys.platform == "win32":
        started = time.perf_counter()
        process = subprocess.Popen(cmd, stdin=DEVNULL, stdout=DEVNULL, stderr=PIPE)
        _, stderr = process.communicate()
        wall_s = time.perf_counter() - started
        # Handle процесса живёт до сборки Popen, поэтому GetProcessTimes работает после выхода.
        cpu_s = _windows_process_cpu_s(int(process._handle))
    else:
        import resource

        before = resource.getrusage(resource.RUSAGE_CHILDREN)
        started = time.perf_counter()
        process = subprocess.Popen(cmd, stdin=DEVNULL, stdout=DEVNULL, stderr=PIPE)
        _, stderr = process.communicate()
        wall_s = time.perf_counter() - started
        after = resource.getrusage(resource.RUSAGE_CHILDREN)
        cpu_s = (after.ru_utime - before.ru_utime) + (after.ru_stime - before.ru_stime)

    if process.returncode != 0:
        tail = stderr.decode(errors="replace")[-2000:]
        raise RuntimeError(f"Command failed ({process.returncode}): {' '.join(cmd)}\n{tail}")
    return Cost(wall_s=wall_s, cpu_s=cpu_s)


def _ffmpeg_base() -> list[str]:
    return [_CONFIG.ffmpeg.path, "-hide_banner", "-nostdin", "-y", "-loglevel", "error"]


def extract_cmd(media: MediaInput, audio_slice: AudioSlice, variant: Variant, target: Path) -> list[str]:
    """Продуктовая команда синхронизированного извлечения, в которой меняется только кодек/контейнер."""
    base = build_synchronized_audio_cmd(_CONFIG, media.path, audio_slice)
    codec_at = base.index("-c:a")
    if base[codec_at:] != _SYNC_TAIL:
        raise RuntimeError(f"build_synchronized_audio_cmd tail changed: {base[codec_at:]} — update the bench")
    return [*base[:codec_at], *variant.codec_args, "-threads", _THREADS, str(target)]


def transcode_cmd(source: Path, variant: Variant, target: Path) -> list[str]:
    return [*_ffmpeg_base(), "-i", str(source), "-map", "0:a:0", *variant.codec_args, "-threads", _THREADS, str(target)]


def decode_cmd(source: Path, target: Path) -> list[str]:
    """Продуктовая ``normalize`` транскрипции (16 kHz mono pcm_s16le)."""
    return [*_PROCESSOR._normalize_cmd(source, sample_rate=RATE, channels=1), str(target)]


def chunk_cmd(source: Path, chunk: AudioChunk, mode: str, target: Path) -> list[str]:
    if mode == "atrim":
        return [*_PROCESSOR._extract_cmd(source, chunk), str(target)]
    start_s = ms_to_seconds(chunk.start_ms)
    duration_s = ms_to_seconds(chunk.end_ms - chunk.start_ms)
    return [
        *_ffmpeg_base(),
        "-ss",
        start_s,
        "-i",
        str(source),
        "-t",
        duration_s,
        "-c:a",
        "pcm_s16le",
        "-threads",
        _THREADS,
        str(target),
    ]


def ffmpeg_version() -> str:
    result = subprocess.run([_CONFIG.ffmpeg.path, "-hide_banner", "-version"], capture_output=True, check=True)
    return result.stdout.decode(errors="replace").splitlines()[0]


def probe_input(path: Path) -> MediaInput:
    result = subprocess.run(
        [
            _CONFIG.ffprobe.path,
            "-v",
            "error",
            "-select_streams",
            "a:0",
            "-show_entries",
            "stream=index:format=start_time,duration",
            "-of",
            "json",
            str(path),
        ],
        capture_output=True,
        check=True,
    )
    payload = json.loads(result.stdout)
    streams = payload.get("streams") or []
    if not streams:
        raise SystemExit(f"No audio stream in {path}")
    fmt = payload.get("format") or {}
    start = fmt.get("start_time")
    origin_us = round(float(start) * 1_000_000) if start not in {None, "N/A"} else 0
    return MediaInput(
        path=path,
        stream_index=int(streams[0]["index"]),
        origin_us=origin_us,
        duration_s=float(fmt.get("duration") or 0.0),
    )


def synthesize_source(workdir: Path) -> Path:
    """Speech-like AAC 48 kHz stereo (как типичная дорожка видеозвонка)."""
    target = workdir / "synthetic.m4a"
    seconds = f"{SYNTH_MINUTES * 60:.3f}"
    graph = (
        f"aevalsrc=exprs='{_SYNTH_EXPR}':s=16000:d={seconds}[v];"
        f"anoisesrc=c=pink:r=16000:a=0.02:d={seconds}[n];"
        "[v][n]amix=inputs=2:normalize=0,aresample=48000,aformat=channel_layouts=stereo[a]"
    )
    run_ffmpeg([*_ffmpeg_base(), "-filter_complex", graph, "-map", "[a]", "-c:a", "aac", "-b:a", "128k", str(target)])
    return target


def input_for(minutes: float, base: MediaInput, inputs_dir: Path) -> MediaInput:
    """Исходник нужной длины: сам base или его зацикленная копия аудио-дорожки (stream copy)."""
    seconds = minutes * 60
    if seconds <= base.duration_s:
        return base

    target = inputs_dir / f"loop_{minutes:g}m.mka"
    if not target.is_file():
        run_ffmpeg(
            [
                *_ffmpeg_base(),
                "-stream_loop",
                "-1",
                "-i",
                str(base.path),
                "-map",
                f"0:{base.stream_index}",
                "-c",
                "copy",
                "-t",
                f"{seconds:.3f}",
                "-f",
                "matroska",
                str(target),
            ]
        )
    looped = probe_input(target)
    if looped.duration_s + 1 < seconds:
        raise RuntimeError(f"Looped input too short: {looped.duration_s:.1f}s < {seconds:.1f}s")
    return looped


def measure(stage: str, variant: str, minutes: float, cmd: Sequence[str], target: Path) -> Sample:
    for _ in range(WARMUP):
        run_ffmpeg(cmd)
    costs = [run_ffmpeg(cmd) for _ in range(REPEAT)]
    walls = tuple(cost.wall_s for cost in costs)
    cpus = tuple(cost.cpu_s for cost in costs)
    return Sample(
        stage=stage,
        variant=variant,
        minutes=minutes,
        wall_p50_s=statistics.median(walls),
        wall_p95_s=percentile(walls, 95),
        cpu_p50_s=statistics.median(cpus),
        cpu_p95_s=percentile(cpus, 95),
        output_bytes=target.stat().st_size,
        wall_s=walls,
        cpu_s=cpus,
    )


# --- PCM / fidelity ---------------------------------------------------------------------------------------------


def read_wav(path: Path) -> tuple[np.ndarray, int, int]:
    with wave.open(str(path), "rb") as wav:
        if wav.getsampwidth() != 2 or wav.getcomptype() != "NONE":
            raise RuntimeError(f"Unexpected WAV layout: {path}")
        frames = wav.readframes(wav.getnframes())
        return np.frombuffer(frames, dtype="<i2"), wav.getframerate(), wav.getnchannels()


def read_pcm16k(path: Path) -> np.ndarray:
    pcm, rate, channels = read_wav(path)
    if rate != RATE or channels != 1:
        raise RuntimeError(f"Expected 16 kHz mono, got {rate} Hz x{channels}: {path}")
    return pcm


def find_lag(ref: np.ndarray, test: np.ndarray, *, max_lag: int = 960, window: int = 10 * RATE) -> int:
    """Сдвиг test относительно ref (в samples) по максимуму нормированной корреляции в середине записи."""
    window = min(window, len(ref) // 2, len(test) // 2)
    if window <= 0:
        return 0
    center = max(max_lag, (min(len(ref), len(test)) - window) // 2)
    reference = ref[center : center + window].astype(np.float64)
    best_lag, best_score = 0, -math.inf
    for lag in range(-max_lag, max_lag + 1):
        start = center + lag
        if start < 0 or start + window > len(test):
            continue
        candidate = test[start : start + window].astype(np.float64)
        norm = float(np.linalg.norm(candidate))
        score = float(np.dot(reference, candidate)) / norm if norm else -math.inf
        if score > best_score:
            best_lag, best_score = lag, score
    return best_lag


def snr_db(ref: np.ndarray, test: np.ndarray, lag: int, *, block: int = 4 * 1024 * 1024) -> float | None:
    if lag >= 0:
        aligned_ref, aligned_test = ref, test[lag:]
    else:
        aligned_ref, aligned_test = ref[-lag:], test
    count = min(len(aligned_ref), len(aligned_test))
    signal = noise = 0.0
    for start in range(0, count, block):
        expected = aligned_ref[start : min(start + block, count)].astype(np.float64)
        diff = expected - aligned_test[start : min(start + block, count)].astype(np.float64)
        signal += float(np.dot(expected, expected))
        noise += float(np.dot(diff, diff))
    if noise == 0:
        return None
    if signal == 0:
        return -math.inf
    return 10 * math.log10(signal / noise)


def compare_pcm(ref: np.ndarray, test: np.ndarray, *, minutes: float, variant: str, path: str) -> Fidelity:
    exact = len(ref) == len(test) and np.array_equal(ref, test)
    lag = 0 if exact else find_lag(ref, test)
    return Fidelity(
        minutes=minutes,
        variant=variant,
        path=path,
        ref_samples=len(ref),
        test_samples=len(test),
        bit_exact=exact,
        lag_samples=lag,
        snr_db=None if exact else snr_db(ref, test, lag),
    )


# --- VAD --------------------------------------------------------------------------------------------------------


class _RecordingState:
    """Обёртка над продуктовой ``_VadStateMachine``: запоминает события начала/конца речи."""

    def __init__(self, inner: Any) -> None:
        self._inner = inner
        self.events: list[tuple[int | None, int | None]] = []

    def process(self, *, probability: float, window_samples: int) -> Any:
        event = self._inner.process(probability=probability, window_samples=window_samples)
        if event is not None:
            self.events.append((event.start, event.end))
        return event

    def segments_ms(self, total_samples: int) -> tuple[tuple[int, int], ...]:
        segments: list[tuple[int, int]] = []
        opened: int | None = None
        for start, end in self.events:
            if start is not None:
                opened = start
            elif end is not None and opened is not None:
                segments.append((opened, end))
                opened = None
        if opened is not None:
            segments.append((opened, total_samples))
        return tuple((round(s * 1000 / RATE), round(e * 1000 / RATE)) for s, e in segments)


class VadProbe:
    """Продуктовый ``SileroVad._process_stream`` поверх PCM в памяти (без отдельного ffmpeg-декода)."""

    def __init__(self) -> None:
        from src.infra.vad.silero.config import SileroVadConfig
        from src.infra.vad.silero.vad import SileroVad, _VadStateMachine

        if not VAD_MODEL.is_file():
            raise SystemExit(f"Silero VAD model not found: {VAD_MODEL} (set SILERO_VAD_MODEL_PATH)")
        self.config = SileroVadConfig(model_path=VAD_MODEL)
        self._vad = SileroVad(self.config)
        self._state_factory = _VadStateMachine

    def run(self, pcm: np.ndarray) -> VadRun:
        recorder = _RecordingState(self._state_factory(self.config))
        started = time.perf_counter()
        boundaries = self._vad._process_stream(
            BytesIO(pcm.tobytes()),
            self._vad._model.create_stream(),
            recorder,  # type: ignore[arg-type]
        )
        elapsed = time.perf_counter() - started
        return VadRun(
            segments_ms=recorder.segments_ms(len(pcm)),
            boundaries_ms=tuple(boundaries),
            elapsed_s=elapsed,
        )


def _nearest_drift_ms(ref: Sequence[int], test: Sequence[int]) -> tuple[float | None, float | None, float | None]:
    if not ref or not test:
        return None, None, None
    candidates = np.asarray(sorted(test), dtype=np.int64)
    points = np.asarray(ref, dtype=np.int64)
    index = np.searchsorted(candidates, points)
    left = candidates[np.clip(index - 1, 0, len(candidates) - 1)]
    right = candidates[np.clip(index, 0, len(candidates) - 1)]
    drift = np.minimum(np.abs(points - left), np.abs(points - right)).astype(np.float64)
    return float(np.median(drift)), percentile(drift.tolist(), 95), float(drift.max())


def _speech_iou(ref: Sequence[tuple[int, int]], test: Sequence[tuple[int, int]], total_ms: int) -> float:
    size = total_ms // 10 + 1
    ref_mask, test_mask = np.zeros(size, dtype=bool), np.zeros(size, dtype=bool)
    for start, end in ref:
        ref_mask[start // 10 : end // 10] = True
    for start, end in test:
        test_mask[start // 10 : end // 10] = True
    union = int(np.count_nonzero(ref_mask | test_mask))
    return int(np.count_nonzero(ref_mask & test_mask)) / union if union else 1.0


def compare_vad(ref: VadRun, test: VadRun, *, minutes: float, variant: str, total_ms: int) -> VadOutcome:
    ref_edges = [edge for segment in ref.segments_ms for edge in segment]
    test_edges = [edge for segment in test.segments_ms for edge in segment]
    edge_p50, edge_p95, edge_max = _nearest_drift_ms(ref_edges, test_edges)
    boundary_p50, boundary_p95, boundary_max = _nearest_drift_ms(ref.boundaries_ms, test.boundaries_ms)

    chunking = AudioChunkingConfig()
    ref_plan = plan_audio_chunks(duration_ms=total_ms, boundaries=ref.boundaries_ms, config=chunking)
    test_plan = plan_audio_chunks(duration_ms=total_ms, boundaries=test.boundaries_ms, config=chunking)
    plan_shift = (
        max(abs(a.accepted_end_ms - b.accepted_end_ms) for a, b in zip(ref_plan, test_plan, strict=True))
        if len(ref_plan) == len(test_plan)
        else None
    )
    return VadOutcome(
        minutes=minutes,
        variant=variant,
        processed_minutes=total_ms / 60_000,
        ref_segments=len(ref.segments_ms),
        test_segments=len(test.segments_ms),
        speech_iou=_speech_iou(ref.segments_ms, test.segments_ms, total_ms),
        edge_drift_ms_p50=edge_p50,
        edge_drift_ms_p95=edge_p95,
        edge_drift_ms_max=edge_max,
        ref_boundaries=len(ref.boundaries_ms),
        test_boundaries=len(test.boundaries_ms),
        boundary_drift_ms_p50=boundary_p50,
        boundary_drift_ms_p95=boundary_p95,
        boundary_drift_ms_max=boundary_max,
        plan_chunks_ref=len(ref_plan),
        plan_chunks_test=len(test_plan),
        plan_max_shift_ms=plan_shift,
        ref_vad_s=ref.elapsed_s,
        test_vad_s=test.elapsed_s,
    )


# --- chunks -----------------------------------------------------------------------------------------------------


def _sample_indices(total: int, samples: int) -> tuple[int, ...]:
    if total <= samples:
        return tuple(range(total))
    return tuple(sorted({round(value) for value in np.linspace(0, total - 1, samples)}))


def run_chunks(minutes: float, sources: dict[str, tuple[Variant, Path]], workdir: Path) -> list[ChunkResult]:
    chunks = plan_audio_chunks(duration_ms=round(minutes * 60_000), boundaries=(), config=AudioChunkingConfig())
    indices = _sample_indices(len(chunks), CHUNK_SAMPLES)
    reference: dict[int, np.ndarray] = {}
    results: list[ChunkResult] = []

    for name, (variant, source) in sources.items():
        for mode in ("atrim", "seek"):
            walls: list[float] = []
            cpus: list[float] = []
            exact: bool | None = True if variant.lossless else None
            max_delta_ms = 0.0
            output_rate = 0
            for index in indices:
                chunk = chunks[index]
                target = workdir / f"chunk_{name}_{mode}_{index:04d}.wav"
                cmd = chunk_cmd(source, chunk, mode, target)
                costs = [run_ffmpeg(cmd) for _ in range(CHUNK_REPEAT)]
                walls.append(statistics.median(cost.wall_s for cost in costs))
                cpus.append(statistics.median(cost.cpu_s for cost in costs))

                pcm, output_rate, channels = read_wav(target)
                actual_ms = len(pcm) / channels / output_rate * 1000
                max_delta_ms = max(max_delta_ms, abs(actual_ms - (chunk.end_ms - chunk.start_ms)))
                if name == "wav" and mode == "atrim":
                    reference[index] = pcm
                elif exact is not None:
                    exact = exact and index in reference and np.array_equal(pcm, reference[index])
                target.unlink()

            results.append(
                ChunkResult(
                    minutes=minutes,
                    variant=name,
                    mode=mode,
                    chunks_total=len(chunks),
                    sampled=indices,
                    wall_s=tuple(walls),
                    cpu_s=tuple(cpus),
                    # Стоимость atrim растёт линейно по смещению чанка, поэтому среднее по равномерной
                    # выборке (с первым и последним чанком) × число чанков — оценка полного прохода.
                    est_total_wall_s=statistics.fmean(walls) * len(chunks),
                    est_total_cpu_s=statistics.fmean(cpus) * len(chunks),
                    exact_vs_wav=exact,
                    max_duration_delta_ms=max_delta_ms,
                    output_rate=output_rate,
                )
            )
    return results


# --- report -----------------------------------------------------------------------------------------------------


def _fmt(value: float | None, spec: str = "7.1f") -> str:
    return "-".rjust(len(format(0.0, spec))) if value is None else format(value, spec)


def print_sample(sample: Sample) -> None:
    hours = sample.minutes / 60
    mb = sample.output_bytes / MB
    print(
        f"  {sample.stage:<9} {sample.variant:<9} "
        f"wall p50={sample.wall_p50_s:7.2f}s p95={sample.wall_p95_s:7.2f}s  "
        f"cpu p50={sample.cpu_p50_s:7.2f}s ({sample.cpu_p50_s / hours:6.2f} s/h)  "
        f"size={mb:8.2f}MB ({mb / hours:7.1f} MB/h)"
    )


def print_fidelity(fidelity: Sequence[Fidelity]) -> None:
    print()
    print("Fidelity (PCM после продуктовой normalize vs PCM из извлечённого WAV):")
    print(
        f"  {'min':>6} {'variant':<9} {'path':<9} {'ref samp':>11} {'test samp':>11} {'Δ':>7} exact {'lag':>5} snr dB"
    )
    for item in fidelity:
        snr = "∞" if item.snr_db is None else f"{item.snr_db:.1f}"
        print(
            f"  {item.minutes:>6g} {item.variant:<9} {item.path:<9} {item.ref_samples:>11} {item.test_samples:>11} "
            f"{item.test_samples - item.ref_samples:>+7} {item.bit_exact!s:<5} {item.lag_samples:>5} {snr}"
        )


def print_chunks(results: Sequence[ChunkResult]) -> None:
    if not results:
        return
    print()
    print("Chunk extraction (план plan_audio_chunks без VAD-границ; atrim = продукт, seek = input -ss):")
    for item in results:
        exact = "n/a" if item.exact_vs_wav is None else str(item.exact_vs_wav)
        print(
            f"  {item.minutes:>6g}m {item.variant:<9} {item.mode:<5} chunks={item.chunks_total:>3} "
            f"sampled={len(item.sampled)}  first={item.wall_s[0]:6.2f}s last={item.wall_s[-1]:6.2f}s  "
            f"est.total wall={item.est_total_wall_s:7.1f}s cpu={item.est_total_cpu_s:7.1f}s  "
            f"exact_vs_wav={exact:<5} Δdur={item.max_duration_delta_ms:5.1f}ms rate={item.output_rate}"
        )


def print_vad(results: Sequence[VadOutcome], timeout_s: float | None) -> None:
    if not results:
        return
    print()
    print("Silero VAD (продуктовая state machine), PCM из WAV vs lossy:")
    for item in results:
        print(
            f"  {item.minutes:>6g}m {item.variant:<9} processed={item.processed_minutes:5.1f}min "
            f"segments {item.ref_segments}->{item.test_segments} IoU={item.speech_iou:.4f}  "
            f"edge drift p50/p95/max={_fmt(item.edge_drift_ms_p50, '.0f')}/{_fmt(item.edge_drift_ms_p95, '.0f')}/"
            f"{_fmt(item.edge_drift_ms_max, '.0f')}ms  "
            f"boundaries {item.ref_boundaries}->{item.test_boundaries} drift p95/max="
            f"{_fmt(item.boundary_drift_ms_p95, '.0f')}/{_fmt(item.boundary_drift_ms_max, '.0f')}ms  "
            f"plan {item.plan_chunks_ref}->{item.plan_chunks_test} shift={_fmt(item.plan_max_shift_ms, '.0f')}ms"
        )
    ref = results[0]
    per_hour = ref.ref_vad_s / (ref.processed_minutes / 60)
    timeout = f"{timeout_s:.0f}s" if timeout_s is not None else "none"
    print(
        f"  VAD speed: {per_hour:.1f}s per audio hour -> 2h ≈ {per_hour * 2:.0f}s "
        f"(SileroVadConfig.process_timeout_s={timeout}; в продукте + ffmpeg-декод в пайп)"
    )


def build_projection(samples: Sequence[Sample], variants: Sequence[Variant]) -> list[dict[str, Any]]:
    minutes = max(sample.minutes for sample in samples)
    by_key = {(s.stage, s.variant): s for s in samples if s.minutes == minutes}
    wav_mbh = by_key["extract", "wav"].output_bytes / MB / (minutes / 60)
    rows = []
    for variant in variants:
        mbh = by_key["extract", variant.name].output_bytes / MB / (minutes / 60)
        rows.append(
            {
                "variant": variant.name,
                "measured_minutes": minutes,
                "mb_per_hour": mbh,
                "ratio_vs_wav": wav_mbh / mbh if mbh else math.inf,
                "size_mb": {str(m): mbh * m / 60 for m in PROJECTION_MINUTES},
                "transfer_s_up_down": {str(m): 2 * mbh * m / 60 / NET_MBPS for m in PROJECTION_MINUTES},
            }
        )
    return rows


def print_projection(rows: Sequence[dict[str, Any]]) -> None:
    print()
    print(
        f"Projection (по замеру {rows[0]['measured_minutes']:g} мин; transfer = upload + download @ {NET_MBPS:g} MB/s):"
    )
    header = "  ".join(f"{m:>4}min MB  xfer s" for m in PROJECTION_MINUTES)
    print(f"  {'variant':<9} {'MB/h':>7} {'ratio':>6}  {header}")
    for row in rows:
        cells = "  ".join(
            f"{row['size_mb'][str(m)]:>9.1f} {row['transfer_s_up_down'][str(m)]:>7.2f}" for m in PROJECTION_MINUTES
        )
        print(f"  {row['variant']:<9} {row['mb_per_hour']:>7.1f} {row['ratio_vs_wav']:>6.2f}  {cells}")


def build_verdict(
    samples: Sequence[Sample],
    fidelity: Sequence[Fidelity],
    vad_results: Sequence[VadOutcome],
    variants: Sequence[Variant],
) -> list[dict[str, Any]]:
    minutes = max(sample.minutes for sample in samples)
    hours = minutes / 60
    by_key = {(s.stage, s.variant): s for s in samples if s.minutes == minutes}
    wav_extract, wav_decode = by_key["extract", "wav"], by_key["decode", "wav"]
    wav_mb = wav_extract.output_bytes / MB

    rows = []
    for variant in variants[1:]:
        extract, decode = by_key["extract", variant.name], by_key["decode", variant.name]
        transcode = by_key.get(("transcode", variant.name))
        mb = extract.output_bytes / MB
        snrs = [f.snr_db for f in fidelity if f.variant == variant.name and f.snr_db is not None]
        vad = next((r for r in vad_results if r.variant == variant.name), None)
        rows.append(
            {
                "variant": variant.name,
                "lossless": variant.lossless,
                "minutes": minutes,
                "ratio": wav_mb / mb if mb else math.inf,
                "extract_extra_cpu_s_per_h": (extract.cpu_p50_s - wav_extract.cpu_p50_s) / hours,
                "transcode_cpu_s_per_h": transcode.cpu_p50_s / hours if transcode else None,
                "decode_extra_cpu_s_per_h": (decode.cpu_p50_s - wav_decode.cpu_p50_s) / hours,
                "transfer_saved_s_per_h": 2 * (wav_mb - mb) / NET_MBPS / hours,
                "bit_exact": all(f.bit_exact for f in fidelity if f.variant == variant.name),
                "min_snr_db": min(snrs) if snrs else None,
                "vad_iou": vad.speech_iou if vad else None,
                "vad_segments": f"{vad.ref_segments}->{vad.test_segments}" if vad else None,
                "vad_boundary_drift_p95_ms": vad.boundary_drift_ms_p95 if vad else None,
                "vad_boundary_drift_max_ms": vad.boundary_drift_ms_max if vad else None,
                "vad_plan_shift_ms": vad.plan_max_shift_ms if vad else None,
            }
        )
    return rows


def print_verdict(rows: Sequence[dict[str, Any]]) -> None:
    print()
    if not rows:
        print("Verdict: no compressed variants configured.")
        return
    print(f"Verdict (вход {rows[0]['minutes']:g} мин, CPU p50 нормирован на час аудио, относительно WAV):")
    for row in rows:
        transcode = _fmt(row["transcode_cpu_s_per_h"], "6.2f")
        exact = "bit-exact" if row["bit_exact"] else f"SNR {_fmt(row['min_snr_db'], '.1f')} dB"
        vad = ""
        if row["vad_iou"] is not None:
            vad = (
                f"  VAD IoU={row['vad_iou']:.4f} segments {row['vad_segments']} "
                f"boundary p95/max={_fmt(row['vad_boundary_drift_p95_ms'], '.0f')}/"
                f"{_fmt(row['vad_boundary_drift_max_ms'], '.0f')}ms "
                f"plan shift={_fmt(row['vad_plan_shift_ms'], '.0f')}ms"
            )
        print(
            f"  {row['variant']:<9} x{row['ratio']:5.2f} smaller  "
            f"extract {row['extract_extra_cpu_s_per_h']:+6.2f} s/h  transcode {transcode} s/h  "
            f"decode {row['decode_extra_cpu_s_per_h']:+6.2f} s/h  "
            f"transfer saved {row['transfer_saved_s_per_h']:5.2f} s/h  {exact}{vad}"
        )

    print()
    flac = [row for row in rows if row["lossless"] and row["bit_exact"]]
    if flac:
        best = max(
            flac,
            key=lambda r: (round(r["ratio"], 1), -(r["extract_extra_cpu_s_per_h"] + r["decode_extra_cpu_s_per_h"])),
        )
        extra = best["extract_extra_cpu_s_per_h"] + best["decode_extra_cpu_s_per_h"]
        transcode_2h = None if best["transcode_cpu_s_per_h"] is None else best["transcode_cpu_s_per_h"] * 2
        print(
            f"H5 claim (FLAC ≈3x, < 1.5 s CPU / 2 h, bit-exact): measured x{best['ratio']:.2f}, "
            f"transcode {_fmt(transcode_2h, '.2f')} s / 2 h, "
            f"extract+decode extra {extra * 2:+.2f} s / 2 h, bit-exact=True."
        )
        if best["ratio"] >= 1.5:
            print(
                f"Recommendation: store intermediate audio as {best['variant']} "
                f"(x{best['ratio']:.2f} smaller, {extra:+.2f} CPU s per audio hour for extract+decode, "
                f"saves {best['transfer_saved_s_per_h']:.2f} s of S3 transfer per hour @ {NET_MBPS:g} MB/s, bit-exact)."
            )
        else:
            print(f"Recommendation: keep WAV — FLAC gain x{best['ratio']:.2f} is too small to justify a format change.")
    else:
        print("Recommendation: no bit-exact FLAC variant measured — keep WAV as the canonical intermediate.")

    for row in (r for r in rows if not r["lossless"]):
        if row["vad_iou"] is None:
            vad_note = "VAD не сравнивался (BENCH_VAD=1)"
        elif row["vad_iou"] >= 0.97 and (row["vad_boundary_drift_p95_ms"] or 0) <= 100:
            vad_note = (
                f"VAD почти не меняется (IoU {row['vad_iou']:.3f}, segments {row['vad_segments']}, "
                f"plan shift {_fmt(row['vad_plan_shift_ms'], '.0f')} ms)"
            )
        else:
            vad_note = f"VAD заметно расходится (IoU {row['vad_iou']:.3f}, segments {row['vad_segments']})"
        print(
            f"  {row['variant']}: x{row['ratio']:.2f}, SNR {_fmt(row['min_snr_db'], '.1f')} dB, {vad_note} — "
            "не bit-exact: годится как формат доставки в ASR/архив, не как канонический intermediate."
        )


@contextlib.contextmanager
def _workdir() -> Iterator[Path]:
    if WORKDIR:
        path = Path(WORKDIR)
        path.mkdir(parents=True, exist_ok=True)
        yield path
        return
    with tempfile.TemporaryDirectory(prefix="bench-audio-", ignore_cleanup_errors=True) as directory:
        yield Path(directory)


def _chunk_sources(variants: Sequence[Variant], extracted: dict[str, Path]) -> dict[str, tuple[Variant, Path]]:
    by_name = {variant.name: variant for variant in variants}
    if CHUNK_VARIANTS:
        names = [name for name in CHUNK_VARIANTS if name in by_name]
    else:
        names = [next((v.name for v in variants if v.name.startswith(prefix)), "wav") for prefix in ("flac", "opus")]
    names = ["wav", *dict.fromkeys(name for name in names if name != "wav")]
    return {name: (by_name[name], extracted[name]) for name in names}


def run(workdir: Path, base: MediaInput, variants: Sequence[Variant]) -> dict[str, Any]:
    samples: list[Sample] = []
    fidelity: list[Fidelity] = []
    chunk_results: list[ChunkResult] = []
    vad_results: list[VadOutcome] = []
    vad = VadProbe() if VAD_ENABLED else None
    vad_minutes = next((m for m in DURATIONS if m >= VAD_MINUTES), DURATIONS[-1])
    inputs_dir = workdir / "inputs"
    inputs_dir.mkdir(exist_ok=True)

    for minutes in DURATIONS:
        media = input_for(minutes, base, inputs_dir)
        audio_slice = AudioSlice(
            stream_index=media.stream_index,
            origin_us=media.origin_us,
            start_ms=0,
            end_ms=round(minutes * 60_000),
        )
        directory = workdir / f"{minutes:g}m"
        directory.mkdir(exist_ok=True)
        print()
        print(f"== {minutes:g} min  (input={media.path.name}, stream={media.stream_index}) ==")

        extracted: dict[str, Path] = {}
        for variant in variants:
            target = directory / f"extract_{variant.name}{variant.suffix}"
            samples.append(
                measure("extract", variant.name, minutes, extract_cmd(media, audio_slice, variant, target), target)
            )
            print_sample(samples[-1])
            extracted[variant.name] = target

        transcoded: dict[str, Path] = {}
        for variant in variants[1:]:
            target = directory / f"transcode_{variant.name}{variant.suffix}"
            samples.append(
                measure("transcode", variant.name, minutes, transcode_cmd(extracted["wav"], variant, target), target)
            )
            print_sample(samples[-1])
            transcoded[variant.name] = target

        reference = read_pcm16k(extracted["wav"])
        if len(reference) != audio_slice.sample_count:
            print(f"  WARNING: WAV has {len(reference)} samples, expected {audio_slice.sample_count}")

        vad_ref: VadRun | None = None
        vad_cap = min(len(reference), round(VAD_MINUTES * 60 * RATE))
        if vad is not None and minutes == vad_minutes:
            vad_ref = vad.run(reference[:vad_cap])

        for variant in variants:
            decoded = directory / f"decoded_{variant.name}.wav"
            samples.append(
                measure("decode", variant.name, minutes, decode_cmd(extracted[variant.name], decoded), decoded)
            )
            print_sample(samples[-1])
            pcm = read_pcm16k(decoded)
            fidelity.append(compare_pcm(reference, pcm, minutes=minutes, variant=variant.name, path="extract"))
            if vad is not None and vad_ref is not None and not variant.lossless:
                test = vad.run(pcm[:vad_cap])
                vad_results.append(
                    compare_vad(vad_ref, test, minutes=minutes, variant=variant.name, total_ms=vad_cap * 1000 // RATE)
                )
            del pcm
            decoded.unlink()

            if variant.name in transcoded:
                run_ffmpeg(decode_cmd(transcoded[variant.name], decoded))
                pcm = read_pcm16k(decoded)
                fidelity.append(compare_pcm(reference, pcm, minutes=minutes, variant=variant.name, path="transcode"))
                del pcm
                decoded.unlink()
        del reference

        if CHUNKS_ENABLED:
            chunk_results.extend(run_chunks(minutes, _chunk_sources(variants, extracted), directory))
        if not WORKDIR:
            shutil.rmtree(directory, ignore_errors=True)

    return {
        "samples": samples,
        "fidelity": fidelity,
        "chunks": chunk_results,
        "vad": vad_results,
        "vad_timeout_s": vad.config.process_timeout_s if vad is not None else None,
    }


def main() -> None:
    if shutil.which(_CONFIG.ffmpeg.path) is None or shutil.which(_CONFIG.ffprobe.path) is None:
        raise SystemExit("ffmpeg/ffprobe not found on PATH")
    if not DURATIONS:
        raise SystemExit("BENCH_DURATIONS is empty")

    variants = build_variants()
    with _workdir() as workdir:
        if VIDEO:
            source = Path(VIDEO)
            if not source.is_file():
                raise SystemExit(f"BENCH_VIDEO not found: {source}")
        else:
            started = time.perf_counter()
            source = synthesize_source(workdir)
            print(f"Synthesized {SYNTH_MINUTES:g} min speech-like AAC in {time.perf_counter() - started:.1f}s")
        base = probe_input(source)

        print(ffmpeg_version())
        print(
            f"Source: {'BENCH_VIDEO' if VIDEO else 'synthetic'} {source.name} ({base.duration_s / 60:.1f} min, "
            f"stream={base.stream_index}, origin_us={base.origin_us})"
        )
        print(
            f"Durations={','.join(f'{m:g}' for m in DURATIONS)} min  repeat={REPEAT} warmup={WARMUP}  "
            f"ffmpeg threads={_THREADS}  variants={','.join(v.name for v in variants)}  "
            f"chunks={'on' if CHUNKS_ENABLED else 'off'}  vad={'on' if VAD_ENABLED else 'off'}"
        )
        result = run(workdir, base, variants)

    print_fidelity(result["fidelity"])
    print_chunks(result["chunks"])
    print_vad(result["vad"], result["vad_timeout_s"])
    projection = build_projection(result["samples"], variants)
    print_projection(projection)
    verdict = build_verdict(result["samples"], result["fidelity"], result["vad"], variants)
    print_verdict(verdict)

    if OUT_PATH:
        path = Path(OUT_PATH)
        path.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            "source": "BENCH_VIDEO" if VIDEO else "synthetic",
            "source_minutes": base.duration_s / 60,
            "durations": list(DURATIONS),
            "repeat": REPEAT,
            "warmup": WARMUP,
            "ffmpeg_threads": _CONFIG.ffmpeg.threads,
            "net_mbps": NET_MBPS,
            "variants": [asdict(variant) for variant in variants],
            "samples": [asdict(sample) for sample in result["samples"]],
            "fidelity": [asdict(item) for item in result["fidelity"]],
            "chunks": [asdict(item) for item in result["chunks"]],
            "vad": [asdict(item) for item in result["vad"]],
            "projection": projection,
            "verdict": verdict,
        }
        path.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")
        print(f"\nWrote JSON report to {path}")


if __name__ == "__main__":
    main()
