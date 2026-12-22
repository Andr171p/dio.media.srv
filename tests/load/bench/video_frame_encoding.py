"""Нагрузочное сравнение кодирования кадров видео: PNG vs JPEG vs WebP и cap стороны в декодере.

Гипотезы:
    H1 — WebP (Q=90) / JPEG (Q=92, 4:4:4) вместо PNG compression=1 для кадров в S3
         уменьшают байты в разы без потерь качества OCR/Vision.
    H2 — ограничение стороны кадра прямо в декодере (2560/1920/1280) вместо full-size 4K,
         который Vision всё равно уменьшает через pyvips.

Что делает:
    - кадры: реальные из BENCH_VIDEO (PyAV, равномерно по ролику) + синтетические
      (doc-* — «скриншот» таблицы 1С с плотным RU/EN текстом и цветным sidebar; photo-* — градиент + шум);
    - рендер RGB тем же кодом, что и продукт (``_render_rgb`` из PyAV decoder, swscale AREA),
      синтетика предварительно переводится в yuv420p как настоящий декодированный кадр;
    - кодирование pyvips (baseline png-c1 — тот же вызов, что ``_materialize_frame``);
    - downstream: decode закодированных байтов + реальный ``PyVipsImagePreparer.prepare(max_side=...)``
      по логике ``load_prepared_image`` для ``NormalizedImageSource`` (resize только если сторона больше);
    - качество: PSNR к исходному RGB, PSNR картинки «глазами Vision» к baseline,
      CER RapidOCR (продуктовый ``RapidOcrRecognizer``) относительно текста baseline png-c1 full-size;
    - прогноз объёма 120/360/900 кадров против ``VideoAnalysisConfig.max_frames_bytes``.

CER считается по нормализованным строкам (lower + схлопывание пробелов), отсортированным лексикографически,
чтобы перестановка строк одного ряда при сдвиге bbox не считалась ошибкой распознавания.

Запуск:
    uv sync --group imaging --group video --group onnx --group ocr --group test
    uv run --group test --group onnx --group imaging --group ocr --group video \
        python tests/load/bench/video_frame_encoding.py

Переменные окружения (опционально):
    BENCH_REPEAT          — повторов на точку (default 5)
    BENCH_WARMUP          — прогрев (default 1)
    BENCH_VIDEO           — путь к реальному видео (default отсутствует → только синтетика)
    BENCH_FRAMES          — сколько кадров брать из видео (default 12)
    BENCH_VIDEO_START_S   — начало выборки кадров, сек (default 10% длительности)
    BENCH_VIDEO_END_S     — конец выборки кадров, сек (default конец ролика)
    BENCH_SYNTH           — CSV синтетики или none (default doc-1080p,doc-4k,photo-1080p,photo-4k)
    BENCH_SYNTH_CRF       — CRF libx264 round-trip для синтетики, 0 = без сжатия (default 23)
    BENCH_ENCODERS        — CSV энкодеров (default png-c1,png-c6,jpeg-q92-444,webp-q90,webp-lossless;
                            доступны также jpeg-q85, webp-q90-smart). При BENCH_OCR=1 автоматически
                            добавляется ref-lsb-noise — эталон нестабильности OCR (±1 LSB шум, не кандидат)
    BENCH_CAPS            — CSV cap стороны для H2 (default 2560,1920,1280)
    BENCH_VISION_SIDE     — max_image_side Vision для downstream prepare (default 1280 = VisionConfig.fast)
    BENCH_OCR             — 1 = считать CER RapidOCR (медленно, default 0)
    BENCH_OCR_FRAMES      — сколько кадров видео гонять через OCR (default 3)
    BENCH_OCR_SYNTH       — 1 = гонять через OCR синтетику doc-* (default 1)
    BENCH_OCR_THREADS     — intra_op потоков ONNX для RapidOCR (default 4; в продукте 1 — абсолютное
                            время OCR тогда не продуктовое, но baseline и варианты считаются одинаково)
    BENCH_MAX_CER         — допустимый CER относительно baseline (default 0.01)
    BENCH_MIN_PSNR        — минимальный PSNR, dB (default 40)
    BENCH_OUT             — путь к JSON-отчёту (default отсутствует)
    RAPID_OCR_MODEL_DIR   — каталог моделей RapidOCR (default <repo>/.models/rapidocr)
"""

from __future__ import annotations

import asyncio
import json
import math
import os
import random
import statistics
import sys
import time
from collections.abc import Awaitable, Callable, Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict, dataclass, field
from fractions import Fraction
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import av
import numpy as np
import pyvips
from av.video.reformatter import VideoReformatter
from numpy.typing import NDArray
from PIL import Image, ImageDraw, ImageFont

from src.application.images.dtos import PreparedImage
from src.application.video_analysis.config import VideoAnalysisConfig
from src.infra.images.preparation.vips import PyVipsConfig, PyVipsImagePreparer
from src.infra.video.decoders.av.config import PyAvConfig
from src.infra.video.decoders.av.decoder import _FrameGeometry, _materialize_frame, _render_rgb

REPEAT = max(1, int(os.getenv("BENCH_REPEAT", "5")))
WARMUP = max(0, int(os.getenv("BENCH_WARMUP", "1")))
VIDEO_PATH = os.getenv("BENCH_VIDEO")
VIDEO_FRAMES = max(1, int(os.getenv("BENCH_FRAMES", "12")))
VIDEO_START_S = float(os.environ["BENCH_VIDEO_START_S"]) if os.getenv("BENCH_VIDEO_START_S") else None
VIDEO_END_S = float(os.environ["BENCH_VIDEO_END_S"]) if os.getenv("BENCH_VIDEO_END_S") else None
_SYNTH_RAW = os.getenv("BENCH_SYNTH", "doc-1080p,doc-4k,photo-1080p,photo-4k").strip().lower()
SYNTH_KINDS = () if _SYNTH_RAW in {"", "none", "0"} else tuple(v.strip() for v in _SYNTH_RAW.split(",") if v.strip())
SYNTH_CRF = int(os.getenv("BENCH_SYNTH_CRF", "23"))
ENCODER_NAMES = tuple(
    value.strip().lower()
    for value in os.getenv("BENCH_ENCODERS", "png-c1,png-c6,jpeg-q92-444,webp-q90,webp-lossless").split(",")
    if value.strip()
)
CAPS = tuple(
    sorted({int(value) for value in os.getenv("BENCH_CAPS", "2560,1920,1280").split(",") if value}, reverse=True)
)
VISION_SIDE = int(os.getenv("BENCH_VISION_SIDE", "1280"))
OCR_ENABLED = os.getenv("BENCH_OCR", "0") == "1"
OCR_FRAMES = max(0, int(os.getenv("BENCH_OCR_FRAMES", "3")))
OCR_SYNTH = os.getenv("BENCH_OCR_SYNTH", "1") == "1"
OCR_THREADS = max(1, int(os.getenv("BENCH_OCR_THREADS", "4")))
MAX_CER = float(os.getenv("BENCH_MAX_CER", "0.01"))
MIN_PSNR = float(os.getenv("BENCH_MIN_PSNR", "40"))
OUT_PATH = os.getenv("BENCH_OUT")

BASELINE = "png-c1"
PROJECTED_FRAME_COUNTS = (120, 360, 900)
OCR_LANGUAGES = ("ru", "en")

# Лимиты внешних провайдеров: кадр уходит в OCR без prepare (NormalizedImageSource), в Vision — как есть,
# если его сторона не больше max_image_side.
YANDEX_OCR_MAX_BYTES = 10_000_000  # src/infra/providers/yandex_cloud/ocr/config.py
YANDEX_OCR_MAX_PIXELS = 20_000_000
AITUNNEL_MAX_BYTES = 10 * 1024 * 1024  # src/infra/providers/aitunnel/vision/consts.py
PROVIDER_MIME_TYPES = frozenset({"image/png", "image/jpeg"})

MIB = 1024 * 1024


@dataclass(frozen=True, slots=True)
class Encoder:
    name: str
    mime_type: str
    lossless: bool
    save: Callable[[pyvips.Image], bytes]


REFERENCE_PREFIX = "ref-"


def _save_lsb_noise(image: pyvips.Image) -> bytes:
    """Эталон шума OCR: PNG c ±1 LSB случайным шумом (PSNR ≈ 50 dB) — визуально неотличим от baseline."""

    pixels = np.frombuffer(image.write_to_memory(), dtype=np.uint8).reshape(image.height, image.width, image.bands)
    noise = np.random.default_rng(0).integers(-1, 2, size=pixels.shape, dtype=np.int16)
    noisy = np.clip(pixels.astype(np.int16) + noise, 0, 255).astype(np.uint8)
    result = pyvips.Image.new_from_memory(noisy.tobytes(), image.width, image.height, image.bands, "uchar")
    return result.copy(interpretation="srgb").pngsave_buffer(compression=1)


ENCODERS: dict[str, Encoder] = {
    encoder.name: encoder
    for encoder in (
        Encoder("png-c1", "image/png", True, lambda image: image.pngsave_buffer(compression=1)),
        Encoder("png-c6", "image/png", True, lambda image: image.pngsave_buffer(compression=6)),
        Encoder("jpeg-q92-444", "image/jpeg", False, lambda image: image.jpegsave_buffer(Q=92, subsample_mode="off")),
        Encoder("jpeg-q85", "image/jpeg", False, lambda image: image.jpegsave_buffer(Q=85)),
        Encoder("webp-q90", "image/webp", False, lambda image: image.webpsave_buffer(Q=90)),
        Encoder("webp-q90-smart", "image/webp", False, lambda image: image.webpsave_buffer(Q=90, smart_subsample=True)),
        Encoder("webp-lossless", "image/webp", True, lambda image: image.webpsave_buffer(lossless=True)),
        Encoder(f"{REFERENCE_PREFIX}lsb-noise", "image/png", False, _save_lsb_noise),
    )
}


@dataclass(frozen=True, slots=True)
class FrameInput:
    """Кадр в виде yuv420p, как его отдаёт декодер (до RGB conversion)."""

    name: str
    group: str
    width: int
    height: int
    yuv: NDArray[np.uint8] = field(repr=False)
    ocr: bool

    def to_video_frame(self) -> av.VideoFrame:
        return av.VideoFrame.from_ndarray(self.yuv, format="yuv420p")


@dataclass(slots=True)
class Sample:
    group: str
    frame: str
    encoder: str
    cap: int | None
    source_width: int
    source_height: int
    width: int
    height: int
    mime_type: str
    lossless: bool
    output_bytes: int
    render_ms: list[float]
    encode_ms: list[float]
    decode_ms: list[float]
    vision_ms: list[float]
    vision_bytes: int
    vision_resized: bool
    vision_error: str | None
    psnr_db: float
    vision_psnr_db: float | None
    ocr_cer: float | None = None
    ocr_chars: int | None = None
    ocr_ms: float | None = None

    @property
    def variant(self) -> str:
        return self.encoder if self.cap is None else f"{self.encoder}@{self.cap}"

    @property
    def yandex_ok(self) -> bool:
        return (
            self.mime_type in PROVIDER_MIME_TYPES
            and self.output_bytes <= YANDEX_OCR_MAX_BYTES
            and self.width * self.height <= YANDEX_OCR_MAX_PIXELS
        )

    @property
    def aitunnel_ok(self) -> bool:
        mime_type = "image/png" if self.vision_resized else self.mime_type
        return (
            self.vision_error is None and mime_type in PROVIDER_MIME_TYPES and self.vision_bytes <= AITUNNEL_MAX_BYTES
        )


def percentile(values: Sequence[float], p: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    index = min(len(ordered) - 1, max(0, round((p / 100) * (len(ordered) - 1))))
    return ordered[index]


# ---------------------------------------------------------------------------
# Входные кадры
# ---------------------------------------------------------------------------

_SYNTH_SPECS: dict[str, tuple[str, int, int, int]] = {
    # kind: (style, width, height, font_px). doc-4k — 4K экран со 150% масштабированием Windows.
    "doc-1080p": ("doc", 1920, 1080, 14),
    "doc-4k": ("doc", 3840, 2160, 20),
    "photo-1080p": ("photo", 1920, 1080, 0),
    "photo-4k": ("photo", 3840, 2160, 0),
}

_DOC_COLUMNS = ("№", "Дата", "Документ", "Контрагент", "Дт", "Кт", "Сумма", "НДС", "Комментарий")
_DOC_COLUMN_WEIGHTS = (0.04, 0.07, 0.22, 0.17, 0.05, 0.05, 0.1, 0.08, 0.22)
_DOC_DOCUMENTS = (
    "Поступление товаров и услуг 0000-000{n}",
    "Реализация (акт, накладная) БП-{n}",
    "Списание с расчётного счёта {n}",
    "Invoice INV-2026/{n}",
    "Операция (бухгалтерский учёт) {n}",
    "Начисление НДС по авансу {n}",
)
_DOC_PARTNERS = (
    "ООО «Ромашка»",
    "АО «Северсталь»",
    "ИП Иванов И.И.",
    "LLC Global Trade",
    "ООО «ТехноСервис-Урал»",
    "ПАО Сбербанк",
    "ФНС России",
)
_DOC_ACCOUNTS = ("60.01", "62.01", "41.01", "19.03", "68.02", "90.02.1", "51", "76.АВ", "10.01")
_DOC_COMMENTS = (
    "Оплата по счёту №{n} от 12.11.2026",
    "Закрытие месяца, регламентная операция",
    "Корректировка остатков (ERP sync)",
    "Аванс поставщику, договор Д-{n}",
    "Возврат излишне уплаченного налога",
    "Reconciliation batch #{n}",
)
_DOC_MENU = (
    "Главное",
    "Продажи",
    "Закупки",
    "Склад",
    "Производство",
    "Банк и касса",
    "Зарплата и кадры",
    "Регламентированный учёт",
    "Отчётность",
    "Администрирование",
)


def _load_font(size: int, *, bold: bool = False) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    names = ("arialbd.ttf", "DejaVuSans-Bold.ttf") if bold else ("arial.ttf", "DejaVuSans.ttf")
    for name in names:
        try:
            return ImageFont.truetype(name, size)
        except OSError:
            continue
    return ImageFont.load_default(size=size)


def _fit_text(text: str, font: ImageFont.FreeTypeFont | ImageFont.ImageFont, width: float) -> str:
    if font.getlength(text) <= width:
        return text
    while text and font.getlength(text + "…") > width:
        text = text[:-1]
    return text + "…" if text else ""


def _cell_text(column: str, row: int, rng: random.Random) -> tuple[str, tuple[int, int, int]]:
    black = (20, 20, 20)
    n = rng.randint(100, 9999)
    match column:
        case "№":
            return str(row), black
        case "Дата":
            return f"{rng.randint(1, 28):02d}.{rng.randint(1, 12):02d}.2026", black
        case "Документ":
            return rng.choice(_DOC_DOCUMENTS).format(n=n), black
        case "Контрагент":
            return rng.choice(_DOC_PARTNERS), black
        case "Дт" | "Кт":
            return rng.choice(_DOC_ACCOUNTS), black
        case "Сумма" | "НДС":
            value = rng.randint(-250_000, 9_900_000)
            text = f"{value:,}".replace(",", " ") + f",{rng.randint(0, 99):02d}"
            return text, (200, 0, 0) if value < 0 else black
        case _:
            return rng.choice(_DOC_COMMENTS).format(n=n), (60, 60, 60)


def render_document(width: int, height: int, font_px: int, *, seed: int) -> NDArray[np.uint8]:
    """«Скриншот» 1С: тулбар, тёмный sidebar, таблица с сеткой, зебра, выделенная строка, красные суммы."""

    rng = random.Random(seed)
    scale = font_px / 14
    font = _load_font(font_px)
    bold = _load_font(font_px, bold=True)

    image = Image.new("RGB", (width, height), (255, 255, 255))
    draw = ImageDraw.Draw(image)

    sidebar = int(240 * scale)
    header = int(44 * scale)
    row_h = int(font_px * 1.7)
    pad = int(6 * scale)

    draw.rectangle((0, 0, sidebar, height), fill=(45, 62, 80))
    for index, item in enumerate(_DOC_MENU):
        y = header + index * int(row_h * 1.4)
        if index == 8:
            draw.rectangle((0, y - pad // 2, sidebar, y + row_h), fill=(255, 196, 0))
            draw.text((pad * 2, y), item, font=bold, fill=(30, 30, 30))
        else:
            draw.text((pad * 2, y), item, font=font, fill=(225, 230, 235))

    draw.rectangle((sidebar, 0, width, header), fill=(251, 237, 158))
    draw.text(
        (sidebar + pad * 2, (header - font_px) // 2),
        "Автоматическое заполнение бухгалтерской отчётности — 1С:ERP Управление предприятием 2 (Accounting)",
        font=bold,
        fill=(40, 40, 40),
    )

    x0, y0 = sidebar + pad * 2, header + pad * 2
    table_w = width - x0 - pad * 2
    xs = [x0]
    for weight in _DOC_COLUMN_WEIGHTS:
        xs.append(xs[-1] + int(table_w * weight))

    draw.rectangle((x0, y0, xs[-1], y0 + row_h), fill=(232, 232, 232))
    for column, left, right in zip(_DOC_COLUMNS, xs, xs[1:], strict=False):
        draw.text(
            (left + pad, y0 + pad // 2), _fit_text(column, bold, right - left - 2 * pad), font=bold, fill=(0, 0, 0)
        )

    y = y0 + row_h
    row = 1
    selected = rng.randint(3, 8)
    while y + row_h <= height - pad:
        if row == selected:
            draw.rectangle((x0, y, xs[-1], y + row_h), fill=(255, 243, 200))
        elif row % 2 == 0:
            draw.rectangle((x0, y, xs[-1], y + row_h), fill=(247, 247, 247))
        for column, left, right in zip(_DOC_COLUMNS, xs, xs[1:], strict=False):
            text, color = _cell_text(column, row, rng)
            draw.text((left + pad, y + pad // 2), _fit_text(text, font, right - left - 2 * pad), font=font, fill=color)
        draw.line((x0, y, xs[-1], y), fill=(190, 190, 190))
        y += row_h
        row += 1

    for x in xs:
        draw.line((x, y0, x, y), fill=(190, 190, 190))
    draw.line((x0, y, xs[-1], y), fill=(190, 190, 190))

    return np.asarray(image, dtype=np.uint8)


def render_photo(width: int, height: int, *, seed: int) -> NDArray[np.uint8]:
    """Photo-like: плавные градиенты + низкочастотные пятна + сенсорный шум."""

    rng = np.random.default_rng(seed)
    y, x = np.mgrid[0:height, 0:width].astype(np.float32)
    x /= width
    y /= height
    channels = []
    for phase in (0.0, 1.3, 2.6):
        base = 128 + 70 * np.sin(2 * np.pi * (x * 1.3 + phase)) * np.cos(2 * np.pi * (y * 0.9 - phase / 3))
        for _ in range(4):
            cx, cy, radius = rng.random(3)
            base += 40 * np.exp(-((x - cx) ** 2 + (y - cy) ** 2) / (0.02 + 0.08 * radius))
        base += rng.normal(0, 6, size=base.shape).astype(np.float32)
        channels.append(base)
    return np.clip(np.stack(channels, axis=-1), 0, 255).astype(np.uint8)


def _rgb_to_yuv(rgb: NDArray[np.uint8]) -> NDArray[np.uint8]:
    """RGB → yuv420p, при SYNTH_CRF > 0 ещё и через libx264, чтобы получить артефакты сжатия как у реального видео."""

    frame = av.VideoFrame.from_ndarray(np.ascontiguousarray(rgb), format="rgb24").reformat(format="yuv420p")
    if SYNTH_CRF <= 0:
        return frame.to_ndarray()

    frame.pts = 0
    encoder = av.CodecContext.create("libx264", "w")
    encoder.width, encoder.height = frame.width, frame.height
    encoder.pix_fmt = "yuv420p"
    encoder.time_base = Fraction(1, 25)
    encoder.options = {"crf": str(SYNTH_CRF), "preset": "medium"}
    decoder = av.CodecContext.create("h264", "r")
    packets = [*encoder.encode(frame), *encoder.encode(None)]
    decoded = [out for packet in [*packets, None] for out in decoder.decode(packet)]
    if not decoded:
        raise RuntimeError("libx264 round-trip produced no frames")
    return decoded[0].to_ndarray()


def build_synthetic_frames() -> list[FrameInput]:
    frames: list[FrameInput] = []
    for seed, kind in enumerate(SYNTH_KINDS, start=1):
        if kind not in _SYNTH_SPECS:
            raise SystemExit(f"Unknown BENCH_SYNTH kind: {kind}. Available: {', '.join(_SYNTH_SPECS)}")
        style, width, height, font_px = _SYNTH_SPECS[kind]
        if style == "doc":
            rgb = render_document(width, height, font_px, seed=seed)
        else:
            rgb = render_photo(width, height, seed=seed)
        frames.append(
            FrameInput(
                name=kind,
                group=kind,
                width=width,
                height=height,
                yuv=_rgb_to_yuv(rgb),
                ocr=OCR_ENABLED and OCR_SYNTH and style == "doc",
            )
        )
    return frames


def load_video_frames(path: Path) -> list[FrameInput]:
    """Берёт BENCH_FRAMES кадров равномерно по [start, end] через keyframe seek + decode до нужного PTS."""

    frames: list[FrameInput] = []
    with av.open(str(path)) as container:
        stream = container.streams.video[0]
        stream.codec_context.thread_count = 2
        if container.duration:
            duration_s = container.duration / 1_000_000
        elif stream.duration is not None and stream.time_base is not None:
            duration_s = float(stream.duration * stream.time_base)
        else:
            raise SystemExit("BENCH_VIDEO: unknown duration")

        start = VIDEO_START_S if VIDEO_START_S is not None else duration_s * 0.1
        end = min(VIDEO_END_S if VIDEO_END_S is not None else duration_s, duration_s) - 1.0
        if end <= start:
            raise SystemExit(f"BENCH_VIDEO: empty range start={start:.1f}s end={end:.1f}s")

        step = (end - start) / max(1, VIDEO_FRAMES - 1)
        targets = [start + step * index for index in range(VIDEO_FRAMES)]
        ocr_every = max(1, VIDEO_FRAMES // OCR_FRAMES) if OCR_FRAMES else 0
        time_base = stream.time_base
        if time_base is None:
            raise SystemExit("BENCH_VIDEO: stream has no time base")

        for index, target in enumerate(targets):
            container.seek(int(target / time_base), stream=stream, backward=True, any_frame=False)
            for frame in container.decode(stream):
                if frame.time is None or frame.time < target:
                    continue
                yuv = frame.reformat(format="yuv420p").to_ndarray()
                selected = bool(ocr_every) and index % ocr_every == 0 and index // ocr_every < OCR_FRAMES
                frames.append(
                    FrameInput(
                        name=f"video@{frame.time:07.1f}s",
                        group="video",
                        width=frame.width,
                        height=frame.height,
                        yuv=yuv,
                        ocr=OCR_ENABLED and selected,
                    )
                )
                break
    return frames


# ---------------------------------------------------------------------------
# Метрики
# ---------------------------------------------------------------------------


def _timed[T](fn: Callable[..., T], *args: object) -> tuple[T, list[float]]:
    for _ in range(WARMUP):
        fn(*args)
    timings: list[float] = []
    result: T | None = None
    for _ in range(REPEAT):
        started = time.perf_counter()
        result = fn(*args)
        timings.append((time.perf_counter() - started) * 1000)
    assert result is not None
    return result, timings


async def _timed_async[T](fn: Callable[..., Awaitable[T]], *args: object, **kwargs: object) -> tuple[T, list[float]]:
    for _ in range(WARMUP):
        await fn(*args, **kwargs)
    timings: list[float] = []
    result: T | None = None
    for _ in range(REPEAT):
        started = time.perf_counter()
        result = await fn(*args, **kwargs)
        timings.append((time.perf_counter() - started) * 1000)
    assert result is not None
    return result, timings


def encode(rgb: NDArray[np.uint8], encoder: Encoder) -> bytes:
    """Повторяет ``_materialize_frame``: tobytes → new_from_memory → srgb → *save_buffer."""

    height, width, _ = rgb.shape
    image = pyvips.Image.new_from_memory(rgb.tobytes(), width, height, 3, "uchar").copy(interpretation="srgb")
    return encoder.save(image)


def decode(content: bytes) -> NDArray[np.uint8]:
    image = pyvips.Image.new_from_buffer(content, "", access="sequential")
    array = np.frombuffer(image.write_to_memory(), dtype=np.uint8).reshape(image.height, image.width, image.bands)
    return array[:, :, :3]


def psnr(reference: NDArray[np.uint8], candidate: NDArray[np.uint8]) -> float:
    """PSNR по общей области (при разнице размеров на 1px из-за округления resize)."""

    height = min(reference.shape[0], candidate.shape[0])
    width = min(reference.shape[1], candidate.shape[1])
    diff = reference[:height, :width, :3].astype(np.int32)
    diff -= candidate[:height, :width, :3]
    mse = float(np.mean(np.square(diff, out=diff)))
    return math.inf if mse == 0 else 10 * math.log10(255**2 / mse)


def levenshtein(a: str, b: str) -> int:
    """Векторизованный по строке DP: O(len(a)) итераций Python вместо O(len(a)·len(b))."""

    if a == b:
        return 0
    if len(a) > len(b):
        a, b = b, a
    if not a:
        return len(b)
    codes = np.frombuffer(b.encode("utf-32-le"), dtype=np.uint32)
    offsets = np.arange(len(b) + 1, dtype=np.int64)
    previous = offsets.copy()
    current = np.empty_like(previous)
    for index, char in enumerate(a, start=1):
        cost = (codes != ord(char)).astype(np.int64)
        current[0] = index
        np.minimum(previous[1:] + 1, previous[:-1] + cost, out=current[1:])
        # Вставки: current[j] = min_k<=j(current[k] + j - k).
        current = np.minimum.accumulate(current - offsets) + offsets
        previous, current = current, previous
    return int(previous[-1])


def canonical_text(lines: Sequence[str]) -> str:
    normalized = (" ".join(line.lower().split()) for line in lines)
    return "\n".join(sorted(line for line in normalized if line))


def character_error_rate(reference: str, hypothesis: str) -> float:
    if not reference:
        return 0.0 if not hypothesis else 1.0
    return levenshtein(reference, hypothesis) / len(reference)


# ---------------------------------------------------------------------------
# Прогон
# ---------------------------------------------------------------------------


class OcrRunner:
    """Продуктовый RapidOcrRecognizer с моделями из RAPID_OCR_MODEL_DIR."""

    def __init__(self) -> None:
        from src.infra.providers.rapidocr import RapidOcrConfig, RapidOcrRecognizer

        model_dir = Path(os.getenv("RAPID_OCR_MODEL_DIR", str(ROOT / ".models" / "rapidocr")))
        self._config = RapidOcrConfig(model_dir=model_dir, intra_op_num_threads=OCR_THREADS)
        if not self._config.detection_model_path.is_file():
            raise SystemExit(f"RapidOCR models missing under {model_dir} (set RAPID_OCR_MODEL_DIR)")
        self._executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="bench-rapidocr")
        self._recognizer = RapidOcrRecognizer(self._config, executor=self._executor)

    async def recognize(self, content: bytes, *, mime_type: str, width: int, height: int) -> tuple[str, float]:
        image = PreparedImage(content=content, mime_type=mime_type, width=width, height=height)  # type: ignore[arg-type]
        started = time.perf_counter()
        response = await self._recognizer.recognize(image, model=self._config.model_revision, languages=OCR_LANGUAGES)
        elapsed_ms = (time.perf_counter() - started) * 1000
        return canonical_text([line.text for line in response.result.lines]), elapsed_ms

    def close(self) -> None:
        self._executor.shutdown(wait=True, cancel_futures=False)


@dataclass(slots=True)
class _Baseline:
    vision_rgb: NDArray[np.uint8] | None = None
    ocr_text: str | None = None


def vision_reference(rgb: NDArray[np.uint8]) -> NDArray[np.uint8]:
    """Что увидел бы Vision без потерь хранения: тот же pyvips resize, что в preparer, прямо из full-size RGB.

    Не зависит от лимитов preparer, поэтому сравнение работает и когда сам png-c1 им отклонён.
    """

    height, width, _ = rgb.shape
    longest = max(width, height)
    if longest <= VISION_SIDE:
        return rgb
    image = pyvips.Image.new_from_memory(rgb.tobytes(), width, height, 3, "uchar").copy(interpretation="srgb")
    resized = image.resize(VISION_SIDE / longest)
    return np.frombuffer(resized.write_to_memory(), dtype=np.uint8).reshape(resized.height, resized.width, 3)


async def _vision_view(
    content: bytes, decoded: NDArray[np.uint8], preparer: PyVipsImagePreparer
) -> tuple[list[float], int, bool, str | None, NDArray[np.uint8] | None]:
    """Логика ``load_prepared_image`` для ``NormalizedImageSource``: prepare только если сторона > max_side."""

    height, width = decoded.shape[:2]
    if max(width, height) <= VISION_SIDE:
        return [0.0], len(content), False, None, decoded
    try:
        prepared, timings = await _timed_async(preparer.prepare, content, max_side=VISION_SIDE)
    except Exception as exc:  # фиксируем отказ preparer (например, лимит max_input_bytes)
        return [], 0, True, f"{type(exc).__name__}: {exc}", None
    return timings, len(prepared.content), True, None, decode(prepared.content)


async def process_frame(
    frame_input: FrameInput,
    *,
    encoders: Sequence[Encoder],
    preparer: PyVipsImagePreparer,
    ocr: OcrRunner | None,
) -> list[Sample]:
    config = PyAvConfig()
    frame = frame_input.to_video_frame()
    geometry = _FrameGeometry(width=frame_input.width, height=frame_input.height, quarter_turns=0)
    reformatter = VideoReformatter()
    full_side = max(frame_input.width, frame_input.height)

    product = _materialize_frame(frame, geometry, reformatter=reformatter, config=config)

    baseline = _Baseline()
    samples: list[Sample] = []
    for cap in (None, *(cap for cap in CAPS if cap < full_side)):
        rgb, render_ms = _timed(
            lambda side: _render_rgb(
                frame, geometry, reformatter=reformatter, max_side=side, threads=config.reformat_threads
            ),
            cap or full_side,
        )
        height, width, _ = rgb.shape
        if cap is None:
            baseline.vision_rgb = vision_reference(rgb)

        for encoder in encoders:
            content, encode_ms = _timed(encode, rgb, encoder)
            if cap is None and encoder.name == BASELINE and config.png_compression == 1 and content != product.content:
                print(f"  WARNING: {frame_input.name}: png-c1 differs from product _materialize_frame output")

            decoded, decode_ms = _timed(decode, content)
            vision_ms, vision_bytes, vision_resized, vision_error, vision_rgb = await _vision_view(
                content, decoded, preparer
            )

            sample = Sample(
                group=frame_input.group,
                frame=frame_input.name,
                encoder=encoder.name,
                cap=cap,
                source_width=frame_input.width,
                source_height=frame_input.height,
                width=width,
                height=height,
                mime_type=encoder.mime_type,
                lossless=encoder.lossless,
                output_bytes=len(content),
                render_ms=render_ms,
                encode_ms=encode_ms,
                decode_ms=decode_ms,
                vision_ms=vision_ms,
                vision_bytes=vision_bytes,
                vision_resized=vision_resized,
                vision_error=vision_error,
                psnr_db=psnr(rgb, decoded),
                vision_psnr_db=(
                    psnr(baseline.vision_rgb, vision_rgb)
                    if baseline.vision_rgb is not None and vision_rgb is not None
                    else None
                ),
            )

            if ocr is not None and frame_input.ocr:
                text, sample.ocr_ms = await ocr.recognize(
                    content, mime_type=encoder.mime_type, width=width, height=height
                )
                if cap is None and encoder.name == BASELINE:
                    baseline.ocr_text = text
                sample.ocr_chars = len(text)
                if baseline.ocr_text:
                    sample.ocr_cer = character_error_rate(baseline.ocr_text, text)
                cer = f"{sample.ocr_cer * 100:.2f}%" if sample.ocr_cer is not None else "-"
                print(
                    f"    ocr {frame_input.name} {sample.variant:<20} {sample.ocr_ms:8.0f}ms"
                    f" chars={len(text)} cer={cer}"
                )

            samples.append(sample)
            del decoded, vision_rgb
    return samples


# ---------------------------------------------------------------------------
# Отчёт
# ---------------------------------------------------------------------------


def _groups(samples: Sequence[Sample]) -> list[str]:
    return list(dict.fromkeys(sample.group for sample in samples))


def _variants(samples: Sequence[Sample]) -> list[tuple[int | None, str]]:
    return list(dict.fromkeys((sample.cap, sample.encoder) for sample in samples))


def _select(samples: Sequence[Sample], group: str, cap: int | None, encoder: str) -> list[Sample]:
    return [s for s in samples if s.group == group and s.cap == cap and s.encoder == encoder]


def _flat(samples: Sequence[Sample], attr: str) -> list[float]:
    return [value for sample in samples for value in getattr(sample, attr)]


def _mean_bytes(samples: Sequence[Sample]) -> float:
    return statistics.fmean(s.output_bytes for s in samples) if samples else 0.0


def _fmt_db(value: float | None) -> str:
    if value is None:
        return "-"
    return "lossless" if math.isinf(value) else f"{value:.1f}"


def _cer_values(samples: Sequence[Sample]) -> list[float]:
    return [s.ocr_cer for s in samples if s.ocr_cer is not None]


def _fmt_cer(samples: Sequence[Sample]) -> str:
    values = _cer_values(samples)
    if not values:
        return "-"
    return f"{statistics.fmean(values) * 100:5.2f}/{max(values) * 100:5.2f}%"


def _limits(samples: Sequence[Sample]) -> str:
    yandex = sum(not s.yandex_ok for s in samples)
    aitunnel = sum(not s.aitunnel_ok for s in samples)
    errors = sum(s.vision_error is not None for s in samples)
    parts = [f"Y✗{yandex}" if yandex else "", f"A✗{aitunnel}" if aitunnel else "", f"prep✗{errors}" if errors else ""]
    return " ".join(part for part in parts if part) or "ok"


def print_table(samples: Sequence[Sample]) -> None:
    header = (
        f"{'variant':<22} {'size':>9}  {'render':>7} {'enc p50':>8} {'enc p95':>8} {'KiB/frm':>9} {'shrink':>7}"
        f"  {'dec p50':>7} {f'vis{VISION_SIDE}':>8}  {'PSNR min':>8} {'vPSNR min':>9}  {'CER mean/max':>14}"
        f" {'OCR p50':>8}  limits"
    )
    for group in _groups(samples):
        group_samples = [s for s in samples if s.group == group]
        frames = len({s.frame for s in group_samples})
        print()
        print(f"[{group}] frames={frames}  (ms: p50 по всем кадрам и повторам; shrink = png-c1 full / variant)")
        print(header)
        print("-" * len(header))
        baseline_bytes = _mean_bytes(_select(samples, group, None, BASELINE))
        for cap, encoder in _variants(group_samples):
            rows = _select(samples, group, cap, encoder)
            psnr_min = min(s.psnr_db for s in rows)
            vision_values = [s.vision_psnr_db for s in rows if s.vision_psnr_db is not None]
            ocr_ms = [s.ocr_ms for s in rows if s.ocr_ms is not None]
            vision_ms = _flat(rows, "vision_ms")
            mean_bytes = _mean_bytes(rows)
            print(
                f"{rows[0].variant:<22} {f'{rows[0].width}x{rows[0].height}':>9}"
                f"  {statistics.median(_flat(rows, 'render_ms')):7.1f}"
                f" {statistics.median(_flat(rows, 'encode_ms')):8.1f} {percentile(_flat(rows, 'encode_ms'), 95):8.1f}"
                f" {mean_bytes / 1024:9.1f} {baseline_bytes / mean_bytes if mean_bytes else 0:6.1f}x"
                f"  {statistics.median(_flat(rows, 'decode_ms')):7.1f}"
                f" {f'{statistics.median(vision_ms):.1f}' if vision_ms else '-':>8}"
                f"  {_fmt_db(psnr_min):>8} {_fmt_db(min(vision_values) if vision_values else None):>9}"
                f"  {_fmt_cer(rows):>14} {f'{statistics.median(ocr_ms):.0f}' if ocr_ms else '-':>8}"
                f"  {_limits(rows)}"
            )
    print()
    print(
        f"limits: Y✗ — кадр не пройдёт Yandex OCR (mime не PNG/JPEG или > {YANDEX_OCR_MAX_BYTES / 1e6:.0f} MB),"
        f" A✗ — Vision payload не пройдёт AI Tunnel (mime/10 MiB), prep✗ — отказ PyVipsImagePreparer."
    )


def print_budget(samples: Sequence[Sample], budget: int) -> None:
    print()
    print(f"Frames byte budget: VideoAnalysisConfig.max_frames_bytes = {budget / MIB:.0f} MiB")
    counts = "".join(f" {f'{n} frm':>10}" for n in PROJECTED_FRAME_COUNTS)
    header = f"{'group':<12} {'variant':<22} {'MiB/frm':>8} {'max MiB':>8}{counts} {'fits':>7}"
    print(header)
    print("-" * len(header))
    for group in _groups(samples):
        group_samples = [s for s in samples if s.group == group]
        for cap, encoder in _variants(group_samples):
            rows = _select(samples, group, cap, encoder)
            mean_bytes = _mean_bytes(rows)
            projected = "".join(
                f" {n * mean_bytes / MIB:7.0f}{'!' if n * mean_bytes > budget else ' '}MB"
                for n in PROJECTED_FRAME_COUNTS
            )
            print(
                f"{group:<12} {rows[0].variant:<22} {mean_bytes / MIB:8.2f}"
                f" {max(s.output_bytes for s in rows) / MIB:8.2f}"
                f"{projected} {int(budget // mean_bytes) if mean_bytes else 0:7d}"
            )
        print("-" * len(header))
    print("'!' — превышение бюджета: prepare_frames падает с VideoLimitExceededError, а не обрезает выборку.")


@dataclass(frozen=True, slots=True)
class _VariantStats:
    variant: str
    mime_type: str
    mean_bytes: float
    encode_p50: float
    render_p50: float
    vision_p50: float | None
    psnr_min: float
    vision_psnr_min: float | None
    cer_mean: float | None
    ocr_p50: float | None
    vision_errors: int

    def passes(self, cer_limit: float = MAX_CER) -> bool:
        cer_ok = self.cer_mean is None or self.cer_mean <= cer_limit
        vision_ok = self.vision_psnr_min is None or self.vision_psnr_min >= MIN_PSNR
        return self.psnr_min >= MIN_PSNR and vision_ok and cer_ok and self.vision_errors == 0


def _stats(samples: Sequence[Sample], group: str, cap: int | None, encoder: str) -> _VariantStats | None:
    rows = _select(samples, group, cap, encoder)
    if not rows:
        return None
    cer = _cer_values(rows)
    ocr_ms = [s.ocr_ms for s in rows if s.ocr_ms is not None]
    vision_ms = _flat(rows, "vision_ms")
    vision_psnr = [s.vision_psnr_db for s in rows if s.vision_psnr_db is not None]
    return _VariantStats(
        variant=rows[0].variant,
        mime_type=rows[0].mime_type,
        mean_bytes=_mean_bytes(rows),
        encode_p50=statistics.median(_flat(rows, "encode_ms")),
        render_p50=statistics.median(_flat(rows, "render_ms")),
        vision_p50=statistics.median(vision_ms) if vision_ms else None,
        psnr_min=min(s.psnr_db for s in rows),
        vision_psnr_min=min(vision_psnr) if vision_psnr else None,
        cer_mean=statistics.fmean(cer) if cer else None,
        ocr_p50=statistics.median(ocr_ms) if ocr_ms else None,
        vision_errors=sum(s.vision_error is not None for s in rows),
    )


def _cer_floor(samples: Sequence[Sample], group: str) -> float:
    """CER эталона ref-lsb-noise: насколько OCR «дрожит» от невидимых изменений пикселей."""

    stats = _stats(samples, group, None, f"{REFERENCE_PREFIX}lsb-noise")
    return stats.cer_mean if stats is not None and stats.cer_mean is not None else 0.0


def _verdict_h1(samples: Sequence[Sample], group: str, ocr_measured: bool) -> _VariantStats | None:
    print(f"H1 (кодек кадра, full-size), группа [{group}]:")
    baseline = _stats(samples, group, None, BASELINE)
    if baseline is None:
        print("  Not enough data (нет baseline png-c1).")
        return None
    floor = _cer_floor(samples, group)
    cer_limit = MAX_CER + floor
    candidates: list[_VariantStats] = []
    for encoder in dict.fromkeys(s.encoder for s in samples if s.group == group and s.cap is None):
        stats = _stats(samples, group, None, encoder)
        if stats is None:
            continue
        if encoder.startswith(REFERENCE_PREFIX):
            status = "ref"
        elif stats.passes():
            status = "ok"
        elif stats.passes(cer_limit):
            status = "≈floor"
        else:
            status = "FAIL"
        cer = f"{stats.cer_mean * 100:.2f}%" if stats.cer_mean is not None else "-"
        print(
            f"  {stats.variant:<16} {stats.mean_bytes / 1024:9.1f} KiB"
            f"  shrink {baseline.mean_bytes / stats.mean_bytes:5.1f}x"
            f"  enc p50 {stats.encode_p50:7.1f}ms ({stats.encode_p50 - baseline.encode_p50:+7.1f})"
            f"  PSNR min {_fmt_db(stats.psnr_min):>8}  vPSNR min {_fmt_db(stats.vision_psnr_min):>8}"
            f"  CER {cer:>6}  prep✗{stats.vision_errors}  [{status}]"
        )
        if status in {"ok", "≈floor"}:
            candidates.append(stats)
    if not ocr_measured:
        print("  OCR quality not measured (BENCH_OCR=0) — критерий только PSNR.")
    elif floor:
        print(
            f"  OCR noise floor (ref-lsb-noise, ±1 LSB): CER {floor * 100:.2f}% —"
            f" '≈floor' = CER ≤ floor + {MAX_CER * 100:.1f}%, т.е. потеря неотличима от нестабильности OCR."
        )
    best = min(candidates, key=lambda s: s.mean_bytes, default=baseline)
    compatible = min(
        (s for s in candidates if s.mime_type in PROVIDER_MIME_TYPES), key=lambda s: s.mean_bytes, default=baseline
    )
    if best.variant == BASELINE:
        print("  Recommendation: ни один вариант не прошёл пороги дешевле baseline — оставить png-c1.")
        return baseline
    print(
        f"  Recommendation: минимум байт при CER ≤ {cer_limit * 100:.2f}% и PSNR ≥ {MIN_PSNR:.0f} dB — {best.variant}"
        f" ({baseline.mean_bytes / best.mean_bytes:.1f}x меньше png-c1)."
    )
    if best.mime_type not in PROVIDER_MIME_TYPES:
        print(
            f"  Лучший совместимый с текущими провайдерами (Yandex OCR / AI Tunnel принимают только PNG/JPEG):"
            f" {compatible.variant} ({baseline.mean_bytes / compatible.mean_bytes:.1f}x)."
        )
    return compatible


def _verdict_h2(samples: Sequence[Sample], encoder: str) -> None:
    groups = [g for g in _groups(samples) if any(s.group == g and s.cap is not None for s in samples)]
    print(f"H2 (cap стороны в декодере), энкодер {encoder}:")
    if not groups:
        print("  Not enough data: нет кадров со стороной больше BENCH_CAPS.")
        return
    worthwhile: list[str] = []
    for group in groups:
        full = _stats(samples, group, None, encoder)
        if full is None:
            continue
        cer_limit = MAX_CER + _cer_floor(samples, group)
        caps = sorted({s.cap for s in samples if s.group == group and s.cap is not None}, reverse=True)
        for cap in caps:
            capped = _stats(samples, group, cap, encoder)
            if capped is None:
                continue
            saved = 1 - capped.mean_bytes / full.mean_bytes
            decoder_delta = (capped.render_p50 + capped.encode_p50) - (full.render_p50 + full.encode_p50)
            vision_delta = (
                f"{capped.vision_p50 - full.vision_p50:+.1f}ms"
                if capped.vision_p50 is not None and full.vision_p50 is not None
                else "n/a(prep✗)"
            )
            cer = f"{capped.cer_mean * 100:.2f}%" if capped.cer_mean is not None else "-"
            ocr_delta = (
                f"{capped.ocr_p50 - full.ocr_p50:+.0f}ms"
                if capped.ocr_p50 is not None and full.ocr_p50 is not None
                else "-"
            )
            print(
                f"  [{group:<11}] cap {cap:>4}: bytes -{saved * 100:4.1f}%"
                f"  decoder render+encode {decoder_delta:+8.1f}ms  vision prepare {vision_delta:>10}"
                f"  OCR {ocr_delta:>8}  CER {cer:>6}  prep✗ {full.vision_errors}→{capped.vision_errors}"
            )
            cer_ok = capped.cer_mean is None or capped.cer_mean <= cer_limit
            decoder_ok = decoder_delta <= 0.05 * (full.render_p50 + full.encode_p50)
            if group != "video" and saved >= 0.3 and cer_ok and decoder_ok:
                worthwhile.append(f"{group}@{cap}" + ("" if capped.cer_mean is not None else " (без OCR-проверки)"))
    if worthwhile:
        print(
            f"  Recommendation: cap оправдан для {', '.join(worthwhile)} (≥30% байт, CER в пороге, декодер не дороже)."
        )
    else:
        print("  Recommendation: cap не даёт выигрыша при соблюдении порогов качества.")


def print_verdict(samples: Sequence[Sample], budget: int) -> None:
    print()
    print(f"Verdict (пороги: CER ≤ {MAX_CER * 100:.1f}% к baseline, PSNR ≥ {MIN_PSNR:.0f} dB):")
    groups = _groups(samples)
    if not groups:
        print("  Not enough data for recommendation.")
        return
    ocr_measured = any(s.ocr_cer is not None for s in samples)
    primary = "video" if "video" in groups else next((g for g in groups if g.startswith("doc")), groups[0])
    chosen = _verdict_h1(samples, primary, ocr_measured)
    for group in groups:
        if group != primary and group.startswith("doc"):
            _verdict_h1(samples, group, ocr_measured)
    print()
    _verdict_h2(samples, BASELINE)
    if chosen is not None and chosen.variant != BASELINE:
        _verdict_h2(samples, chosen.variant)

    print()
    for group in groups:
        stats = _stats(samples, group, None, BASELINE)
        if stats is not None:
            print(
                f"Budget [{group}] png-c1: {budget // stats.mean_bytes:.0f} кадров в {budget / MIB:.0f} MiB"
                f" (900 кадров = {900 * stats.mean_bytes / MIB:.0f} MiB)."
            )


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------


def _resolve_encoders() -> list[Encoder]:
    unknown = [name for name in ENCODER_NAMES if name not in ENCODERS]
    if unknown:
        raise SystemExit(f"Unknown BENCH_ENCODERS: {unknown}. Available: {', '.join(ENCODERS)}")
    names = [BASELINE, *(name for name in ENCODER_NAMES if name != BASELINE)]
    noise_floor = f"{REFERENCE_PREFIX}lsb-noise"
    if OCR_ENABLED and noise_floor not in names:
        names.append(noise_floor)
    return [ENCODERS[name] for name in names]


async def run() -> list[Sample]:
    frames: list[FrameInput] = []
    if VIDEO_PATH:
        path = Path(VIDEO_PATH)
        if not path.is_file():
            raise SystemExit(f"BENCH_VIDEO not found: {path}")
        frames.extend(load_video_frames(path))
    frames.extend(build_synthetic_frames())
    if not frames:
        raise SystemExit("No input frames: set BENCH_VIDEO and/or BENCH_SYNTH")

    encoders = _resolve_encoders()
    print("Frames:")
    for frame in frames:
        print(f"  {frame.name:<18} {frame.group:<12} {frame.width}x{frame.height}  ocr={'yes' if frame.ocr else 'no'}")
    print(f"Encoders: {', '.join(e.name for e in encoders)}  caps: {CAPS}  vision side: {VISION_SIDE}")
    print(f"repeat={REPEAT} warmup={WARMUP} ocr={f'on (threads={OCR_THREADS})' if OCR_ENABLED else 'off'}")
    print()

    vision_executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="bench-vision")
    preparer = PyVipsImagePreparer(PyVipsConfig(), executor=vision_executor)
    ocr = OcrRunner() if OCR_ENABLED else None

    samples: list[Sample] = []
    try:
        for index, frame in enumerate(frames, start=1):
            started = time.perf_counter()
            samples.extend(await process_frame(frame, encoders=encoders, preparer=preparer, ocr=ocr))
            print(f"  [{index}/{len(frames)}] {frame.name:<18} done in {time.perf_counter() - started:6.1f}s")
    finally:
        vision_executor.shutdown(wait=True, cancel_futures=False)
        if ocr is not None:
            ocr.close()
    return samples


def _ensure_pyvips() -> None:
    try:
        pyvips.version(0)
    except OSError as exc:
        print(
            "pyvips imported but libvips shared library is missing.\n"
            "Windows: uv sync --group imaging (pyvips-binary)\n"
            "Linux:   apt install libvips42\n"
            f"Details: {exc}",
            file=sys.stderr,
        )
        raise SystemExit(2) from exc


def _json_float(value: float | None) -> float | None:
    return None if value is None or math.isinf(value) else value


def main() -> None:
    _ensure_pyvips()
    started = time.perf_counter()
    samples = asyncio.run(run())
    budget = VideoAnalysisConfig().max_frames_bytes

    print_table(samples)
    print_budget(samples, budget)
    print_verdict(samples, budget)
    print(f"\nTotal bench time: {time.perf_counter() - started:.1f}s")

    if OUT_PATH:
        path = Path(OUT_PATH)
        path.parent.mkdir(parents=True, exist_ok=True)
        rows = []
        for sample in samples:
            row = asdict(sample)
            row["psnr_db"] = _json_float(sample.psnr_db)
            row["vision_psnr_db"] = _json_float(sample.vision_psnr_db)
            row["variant"] = sample.variant
            row["yandex_ok"] = sample.yandex_ok
            row["aitunnel_ok"] = sample.aitunnel_ok
            rows.append(row)
        payload = {
            "repeat": REPEAT,
            "warmup": WARMUP,
            "video": Path(VIDEO_PATH).name if VIDEO_PATH else None,
            "synthetic": list(SYNTH_KINDS),
            "encoders": [e.name for e in _resolve_encoders()],
            "caps": list(CAPS),
            "vision_side": VISION_SIDE,
            "ocr": OCR_ENABLED,
            "max_cer": MAX_CER,
            "min_psnr": MIN_PSNR,
            "max_frames_bytes": budget,
            "samples": rows,
        }
        path.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")
        print(f"\nWrote JSON report to {path}")


if __name__ == "__main__":
    main()
