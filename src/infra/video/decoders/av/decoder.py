"""
Основные зависимости и компоненты: PyAV + NumPy + PyVips

Синхронная реализация: потоковый итератор, весь цикл декодирования выполняется в выделенном executor,
так как PyAV работает с синхронным FFmpeg.

Основные требования к реализации:
- Не загружать видео или все его кадры в оперативную память.
- Использовать PTS и time base вместо вычисления времени через FPS.
- Поддерживать обработку заданного временного диапазона.
- Создавать уменьшенные RGB-signatures только для кадров-кандидатов.
- Кодировать полноценное изображение только после решения FrameSelector.
- Корректно освобождать native resources даже при досрочном завершении итерации.
- Контролировать размеры кадров, количество декодированных кадров и отмену операции.

В реализацию заложено несколько существенных оптимизаций:
- Streaming iterator. Память не растёт пропорционально длительности видео.
- Keyframe seek. Не требуется декодировать всю запись перед нужным фрагментом.
- Timestamp filtering до RGB conversion. Промежуточные кадры не преобразуются в RGB.
- Thumbnail signatures. Минимизация затрат change detection
- Lazy materialization. PNG создаётся только для выбранных кадров.
- Reformatter reuse. Меньше пересозданий native scaling context.
- PNG compression 1. Меньше CPU на кодирование.
- Bounded decoder threads. Контролируемая нагрузка на Kubernetes node.
- Expiring candidates. Защита от накопления native frames.
- Timestamp extract. Один проход по контейнеру, hold-last для VFR и seek только на длинных прыжках.
"""

from typing import Literal

from collections.abc import Callable, Generator, Iterator
from contextlib import ExitStack, closing, contextmanager
from dataclasses import dataclass
from fractions import Fraction
from pathlib import Path
from struct import unpack

import av
import numpy as np
import pyvips
from av import AVRational
from av.container import InputContainer
from av.sidedata.sidedata import Type as SideDataType
from av.stream import Disposition
from av.video.frame import VideoFrame
from av.video.reformatter import VideoReformatter
from av.video.stream import VideoStream
from numpy.typing import NDArray

from src.application.images.dtos import PreparedImage
from src.application.video.decoder import FrameCandidate
from src.application.video.dtos import FrameSignature
from src.application.video.exceptions import (
    FrameMaterializationError,
    InvalidVideoError,
    InvalidVideoTimestampError,
    UnsupportedVideoError,
    VideoDecodingCancelledError,
    VideoDecodingError,
    VideoLimitExceededError,
)
from src.application.video.frame_extractor import DecodedVideoFrame
from src.application.video.timestamps import normalize_timestamp_ms

from .config import PyAvConfig

_ALLOWED_FORMATS = "mov,mp4,m4a,3gp,3g2,mj2,matroska,webm,avi,mpegts"

# FFmpeg AVColorTransferCharacteristic: SMPTE ST 2084 (PQ), ARIB STD-B67 (HLG).
_HDR_TRANSFER_CHARACTERISTICS = frozenset({16, 18})

_DISPLAY_MATRIX_BYTES = 36

_SEEK_GAP_THRESHOLD_MS = 10_000  # ~1-2 GOP: ближе 10 сек выгоднее декодировать вперёд без seek
_MAX_JPEG_QUALITY = 100


def _to_fraction(value: AVRational | Fraction | None) -> Fraction | None:
    if value is None or value.denominator == 0:
        return None
    return Fraction(value.numerator, value.denominator)


def _check_cancelled(cancelled: Callable[[], bool] | None) -> None:
    if cancelled is not None and cancelled():
        raise VideoDecodingCancelledError("Video decoding was cancelled")


def _fit_size(width: int, height: int, *, max_side: int) -> tuple[int, int]:
    """Уменьшает изображение без изменения пропорций."""

    longest = max(width, height)

    if longest <= max_side:
        return width, height

    return max(1, width * max_side // longest), max(1, height * max_side // longest)


def _validate_dimensions(width: int, height: int, config: PyAvConfig) -> None:
    if width <= 0 or height <= 0:
        raise InvalidVideoError("Invalid video frame dimensions")

    if max(width, height) > config.max_frame_side:
        raise VideoLimitExceededError("Video frame side exceeds configured limit")

    if width * height > config.max_frame_pixels:
        raise VideoLimitExceededError("Video frame pixel count exceeds configured limit")


def _resolve_stream(container: InputContainer, stream_index: int) -> VideoStream:
    for stream in container.streams.video:
        if stream.index != stream_index:
            continue

        if stream.disposition & Disposition.attached_pic:
            raise UnsupportedVideoError("Attached picture is not a video track")

        return stream

    raise InvalidVideoError(f"Video stream {stream_index} was not found")


@dataclass(frozen=True, slots=True)
class _FrameGeometry:
    """Private DTO для разрешения внутренней геометрии."""

    width: int
    height: int

    quarter_turns: int

    @property
    def display_size(self) -> tuple[int, int]:
        return (self.height, self.width) if self.quarter_turns % 2 else (self.width, self.height)


def _resolve_rotation(frame: VideoFrame) -> int:
    """Количество поворотов против часовой стрелки."""

    matrix = frame.side_data.get(SideDataType.DISPLAYMATRIX)

    if matrix is not None:
        raw = bytes(matrix)

        if len(raw) != _DISPLAY_MATRIX_BYTES:
            raise UnsupportedVideoError("Invalid display matrix")

        a, b, u, c, d, v, _, _, w = unpack("=9i", raw)

        unit = 1 << 16

        # Поддерживаем обычные повороты на 90 градусов.
        # Reflection, shear и perspective не игнорируем.
        supported = {(unit, 0, 0, unit), (0, unit, -unit, 0), (-unit, 0, 0, -unit), (0, -unit, unit, 0)}

        if (a, b, c, d) not in supported or u != 0 or v != 0 or w != 1 << 30:
            raise UnsupportedVideoError("Unsupported video display transformation")

    rotation = frame.rotation

    if rotation % 90:
        raise UnsupportedVideoError("Unsupported video rotation")

    return (rotation // 90) % 4


def _resolve_geometry(frame: VideoFrame, *, sample_aspect_ratio: Fraction, config: PyAvConfig) -> _FrameGeometry:
    """Выполняет разрешение и нормализацию геометрии кадра.

    У видео есть одна особенность: физические размеры декодированного кадра могут
    отличаться от его отображаемых пропорций.
    Кроме того, видео со смартфона может физически иметь горизонтальные размеры,
    но содержать display rotation на 90 градусов.

    PyAV предоставляет rotation metadata, однако преобразование кадра в RGB
    само по себе не гарантирует автоматического применения этой ориентации.
    """

    _validate_dimensions(frame.width, frame.height, config)

    if sample_aspect_ratio <= 0:
        raise InvalidVideoError("Invalid sample aspect ratio")

    width = max(1, round(frame.width * sample_aspect_ratio))
    height = frame.height

    _validate_dimensions(width, height, config)

    return _FrameGeometry(width=width, height=height, quarter_turns=_resolve_rotation(frame))


def _render_rgb(
    frame: VideoFrame,
    geometry: _FrameGeometry,
    *,
    reformatter: VideoReformatter,
    max_side: int,
    threads: int,
) -> NDArray[np.uint8]:
    """Выполняет преобразование в RGB.

    Количество потоков намеренно ограниченно, так как native scaler может самостоятельно
    попытаться использовать все доступные процессоры, что нежелательно в Kubernetes.
    """

    width, height = _fit_size(geometry.width, geometry.height, max_side=max_side)

    resized = reformatter.reformat(
        frame,
        width=width,
        height=height,
        format="rgb24",
        interpolation="AREA",
        threads=threads,
    )

    rgb = resized.to_ndarray()

    if geometry.quarter_turns:
        rgb = np.rot90(rgb, k=geometry.quarter_turns)

    return rgb


def _build_signature(
    frame: VideoFrame,
    geometry: _FrameGeometry,
    *,
    reformatter: VideoReformatter,
    thumbnail_side: int,
    threads: int,
) -> FrameSignature:
    rgb = _render_rgb(frame, geometry, reformatter=reformatter, max_side=thumbnail_side, threads=threads)

    height, width, _ = rgb.shape
    source_width, source_height = geometry.display_size

    return FrameSignature(
        width=width,
        height=height,
        source_width=source_width,
        source_height=source_height,
        rgb=rgb.tobytes(),
    )


def _materialize_frame(
    frame: VideoFrame,
    geometry: _FrameGeometry,
    *,
    reformatter: VideoReformatter,
    config: PyAvConfig,
) -> PreparedImage:
    rgb = _render_rgb(
        frame,
        geometry,
        reformatter=reformatter,
        max_side=max(geometry.width, geometry.height),
        threads=config.reformat_threads,
    )

    height, width, _ = rgb.shape

    try:
        image = pyvips.Image.new_from_memory(
            rgb.tobytes(),
            width,
            height,
            3,
            "uchar",
        ).copy(interpretation="srgb")

        content = image.pngsave_buffer(compression=config.png_compression)

    except pyvips.Error:
        raise FrameMaterializationError("Failed to encode video frame") from None

    if len(content) > config.max_image_bytes:
        raise VideoLimitExceededError("Encoded frame exceeds configured byte limit")

    return PreparedImage(content=content, mime_type="image/png", width=width, height=height)


@contextmanager
def _frame_candidate(
    frame: VideoFrame,
    *,
    timestamp_ms: int,
    signature: FrameSignature,
    geometry: _FrameGeometry,
    reformatter: VideoReformatter,
    config: PyAvConfig,
    cancelled: Callable[[], bool] | None,
) -> Iterator[FrameCandidate]:
    """Управление временем жизни candidate.

    Нужен для того, чтобы вызывающий код не удерживал native frame в памяти.
    Контекстный менеджер явно ограничивает lifetime кадра. После перехода к следующему элементу
    callback становится недействительным и больше не удерживает frame.

    Такой подход даёт дополнительную защиту от случайного накопления native allocations.
    """

    active_frame: VideoFrame | None = frame

    def materialize() -> PreparedImage:
        if active_frame is None:
            raise FrameMaterializationError("Frame candidate has expired")

        _check_cancelled(cancelled)
        result = _materialize_frame(active_frame, geometry, reformatter=reformatter, config=config)
        _check_cancelled(cancelled)

        return result

    try:
        yield FrameCandidate(timestamp_ms=timestamp_ms, signature=signature, materialize=materialize)
    finally:
        active_frame = None


def _seek(container: InputContainer, stream: VideoStream, *, origin_us: int, start_ms: int) -> bool:
    """Если потребитель запросил анализ только последней минуты часового видео,
    не нужно последовательно декодировать предыдущие 59 минут.

    Контейнеры без индекса (MPEG-TS) ищут позицию по timestamp и могут попасть на не-keyframe:
    декодер тогда отбрасывает кадры до следующего keyframe или падает на битых ссылках.
    Поэтому позиция проверяется по первому пакету, а ``False`` означает "декодировать с начала".
    """

    time_base = _to_fraction(stream.time_base)

    if time_base is None or time_base <= 0:
        raise InvalidVideoTimestampError("Invalid video stream time base")

    absolute_us = origin_us + start_ms * 1000

    offset = Fraction(absolute_us, 1_000_000) // time_base

    if stream.start_time is not None and offset <= stream.start_time:
        return True

    container.seek(offset, stream=stream, backward=True, any_frame=False)

    landed = next((packet for packet in container.demux(stream) if packet.pts is not None), None)

    if landed is None or landed.pts is None or not landed.is_keyframe or landed.pts > offset:
        return False

    container.seek(offset, stream=stream, backward=True, any_frame=False)
    return True


def _resolve_source(source: Path, config: PyAvConfig) -> Path:
    source = source.resolve(strict=True)

    if not source.is_file():
        raise InvalidVideoError("Video source must be a regular file")

    source_size = source.stat().st_size

    if source_size == 0:
        raise InvalidVideoError("Video source is empty")

    if source_size > config.max_source_bytes:
        raise VideoLimitExceededError("Video source exceeds configured byte limit")

    return source


def _validate_extraction_args(
    *,
    stream_index: int,
    timestamps_ms: tuple[int, ...],
    max_side: int,
    jpeg_quality: int,
    jpeg_subsample: Literal["444"],
) -> None:
    if stream_index < 0:
        raise ValueError("Invalid stream index")

    if max_side <= 0:
        raise ValueError("Invalid max side")

    if not 1 <= jpeg_quality <= _MAX_JPEG_QUALITY:
        raise ValueError("Invalid JPEG quality")

    if jpeg_subsample != "444":
        raise ValueError("Unsupported JPEG subsample")

    if not timestamps_ms:
        raise ValueError("Expected at least one timestamp")

    if timestamps_ms[0] < 0:
        raise ValueError("Invalid timestamp")

    if tuple(sorted(set(timestamps_ms))) != timestamps_ms:
        raise ValueError("Timestamps must be unique and sorted")


def _inspect_decoded_frame(
    frame: object,
    *,
    origin_us: int,
    previous_timestamp_ms: int | None,
    config: PyAvConfig,
) -> tuple[VideoFrame, int]:
    if not isinstance(frame, VideoFrame):
        raise VideoDecodingError("Unexpected decoded frame type")

    if frame.is_corrupt:
        raise InvalidVideoError("Corrupted video frame")

    _validate_dimensions(frame.width, frame.height, config)

    timestamp_ms = normalize_timestamp_ms(frame.pts, _to_fraction(frame.time_base), origin_us=origin_us)

    if previous_timestamp_ms is not None and timestamp_ms < previous_timestamp_ms:
        raise InvalidVideoTimestampError("Non-monotonic video timestamps")

    if frame.color_trc in _HDR_TRANSFER_CHARACTERISTICS:
        raise UnsupportedVideoError("HDR video requires tone mapping")

    if frame.interlaced_frame:
        raise UnsupportedVideoError("Interlaced video requires deinterlacing")

    return frame, timestamp_ms


def _jpeg_subsample_mode(jpeg_subsample: Literal["444"]) -> pyvips.enums.ForeignSubsample:
    if jpeg_subsample != "444":
        raise ValueError("Unsupported JPEG subsample")

    return pyvips.enums.ForeignSubsample.OFF  # 4:4:4 - чёткий текст UI


def _encode_image(
    rgb: NDArray[np.uint8],
    *,
    image_format: Literal["jpeg", "png"],
    png_compression: int,
    max_image_bytes: int,
    jpeg_quality: int = 90,
    jpeg_subsample: Literal["444"] = "444",
) -> PreparedImage:
    height, width, _ = rgb.shape

    try:
        image = pyvips.Image.new_from_memory(rgb.tobytes(), width, height, 3, "uchar").copy(interpretation="srgb")

        if image_format == "jpeg":
            content = image.jpegsave_buffer(
                Q=jpeg_quality,
                subsample_mode=_jpeg_subsample_mode(jpeg_subsample),
                strip=True,  # type: ignore
            )
            mime_type: Literal["image/jpeg", "image/png"] = "image/jpeg"
        else:
            content = image.pngsave_buffer(compression=png_compression, strip=True)  # type: ignore
            mime_type = "image/png"
    except pyvips.Error:
        raise FrameMaterializationError("Failed to encode video frame") from None

    if len(content) > max_image_bytes:
        raise VideoLimitExceededError("Encoded frame exceeds configured byte limit")

    return PreparedImage(content=content, mime_type=mime_type, width=width, height=height)


@dataclass(frozen=True, slots=True)
class _FrameSlot:
    """Пара "декодированный кадр + нормализованный timestamp" для скользящего окна курсора."""

    frame: VideoFrame
    timestamp_ms: int


@dataclass(slots=True)
class _EncodedFrameCache:
    """Кэш последнего закодированного кадра для устранения повторного рендеринга при hold-last.

    В VFR-потоках или при плотной сетке `timestamps_ms` несколько запрошенных моментов могут
    указывать на один и тот же кадр. Кэш хранит только последний результат (O(1) памяти),
    чтобы не повторять `VideoReformatter.reformat` и кодирование PNG/JPEG.
    """

    frame_id: int | None = None
    pts: int | None = None
    timestamp_ms: int | None = None
    image: PreparedImage | None = None

    def get(self, slot: _FrameSlot) -> PreparedImage | None:
        if self.image is None:
            return None

        # Совпадение по PTS надёжно только если PTS задан; иначе опираемся на конкретный объект кадра
        if slot.frame.pts is not None:
            if self.pts == slot.frame.pts and self.timestamp_ms == slot.timestamp_ms:
                return self.image
            return None

        if self.frame_id == id(slot.frame):
            return self.image

        return None

    def put(self, slot: _FrameSlot, image: PreparedImage) -> None:
        self.frame_id = id(slot.frame)
        self.pts = slot.frame.pts
        self.timestamp_ms = slot.timestamp_ms
        self.image = image

    def clear(self) -> None:
        self.frame_id = None
        self.pts = None
        self.timestamp_ms = None
        self.image = None


class _ExtractionCursor:
    """Потоковый курсор декодирования с семантикой hold-last и управлением native-ресурсами.

    Инкапсулирует скользящее окно `(prev, current, last_seen)`, счётчик декодированных кадров,
    проверку отмены и жизненный цикл `InputContainer` / `VideoStream` через `ExitStack`.

    Оптимизации и гарантии:
    - Один проход по отсортированному списку `timestamps_ms` без накопления кадров в памяти.
    - Hold-last для VFR и моментов между кадрами (если следующий кадр уже `> target_ms`,
      отдаётся предыдущий декодированный кадр).
    - Безопасный fallback при `seek` / `reopen`: если контейнер без индекса (например, MPEG-TS)
      не даёт валидно спозиционироваться или после seek поток пуст, курсор отключает seek
      для текущего прохода и переоткрывает поток с начала.
    """

    def __init__(
        self,
        decoder: "PyAvVideoDecoder",
        source: Path,
        *,
        stream_index: int,
        origin_us: int,
        cancelled: Callable[[], bool] | None,
    ) -> None:
        self._decoder = decoder
        # noinspection PyProtectedMember
        self._config = decoder._config
        self._source = source
        self._stream_index = stream_index
        self._origin_us = origin_us
        self._cancelled = cancelled

        self._stack = ExitStack()
        self._container: InputContainer
        self._stream: VideoStream
        self._decode_iter: Iterator[object]
        self._sar: Fraction

        self._seek_enabled = self._config.seek_enabled
        self._just_seeked = False
        self._decoded_count = 0
        self._previous_timestamp_ms: int | None = None

        self._prev: _FrameSlot | None = None
        self._current: _FrameSlot | None = None
        self._last_seen: _FrameSlot | None = None

        self._open_stream()

    @property
    def sample_aspect_ratio(self) -> Fraction:
        return self._sar

    def _open_stream(self) -> None:
        """Переоткрывает контейнер и сбрасывает окно декодирования, закрывая старый ``ExitStack``."""

        self._reset_window()
        self._stack.close()
        self._stack = ExitStack()

        # noinspection PyProtectedMember
        container, stream = self._decoder._open(self._stack, self._source, self._stream_index)
        sar = _to_fraction(stream.sample_aspect_ratio)

        self._container = container
        self._stream = stream
        self._sar = sar if sar else Fraction(1)
        self._decode_iter = iter(container.decode(stream))
        self._just_seeked = False

    def _reset_window(self) -> None:
        """Сбрасывает окно кадров и метку seek после перемотки или переоткрытия потока."""

        self._prev = None
        self._current = None
        self._last_seen = None
        self._previous_timestamp_ms = None
        self._just_seeked = False

    def _should_seek(self, target_ms: int) -> bool:
        """Проверяет, оправдан ли прыжок по keyframe вместо последовательного декодирования."""

        if not self._seek_enabled:
            return False

        gap_ms = target_ms if self._current is None else target_ms - self._current.timestamp_ms
        return gap_ms > _SEEK_GAP_THRESHOLD_MS

    def _try_seek(self, target_ms: int) -> None:
        """Пытается перемотать поток к ``target_ms``; при ошибке отключает seek и переоткрывает файл."""

        try:
            positioned = _seek(self._container, self._stream, origin_us=self._origin_us, start_ms=target_ms)
        except av.FFmpegError:
            positioned = False

        if positioned:
            self._reset_window()
            self._decode_iter = iter(self._container.decode(self._stream))
            self._just_seeked = True
            return

        self._seek_enabled = False
        _check_cancelled(self._cancelled)
        self._open_stream()

    def _next_slot(self) -> _FrameSlot | None:
        """Декодирует и валидирует следующий кадр, сдвигая окно ``(prev, current, last_seen)``."""

        for raw_frame in self._decode_iter:
            _check_cancelled(self._cancelled)
            self._decoded_count += 1

            if self._decoded_count > self._config.max_decoded_frames:
                raise VideoLimitExceededError("Decoded frame count exceeds configured limit")

            frame, timestamp_ms = _inspect_decoded_frame(
                raw_frame,
                origin_us=self._origin_us,
                previous_timestamp_ms=self._previous_timestamp_ms,
                config=self._config,
            )

            self._previous_timestamp_ms = timestamp_ms
            slot = _FrameSlot(frame=frame, timestamp_ms=timestamp_ms)

            self._prev = self._current
            self._current = slot
            self._last_seen = slot
            self._just_seeked = False

            return slot

        return None

    def _hold_slot(self, fallback: _FrameSlot | None = None) -> _FrameSlot:
        """Кадр на момент ``target_ms``: последний кадр с timestamp ``<= target_ms``."""

        if self._prev is not None:
            return self._prev

        if self._current is not None:
            return self._current

        if fallback is not None:
            return fallback

        raise InvalidVideoError("Video stream contains no decodable frames")

    def _last_decoded_slot(self) -> _FrameSlot:
        """Последний кадр потока: на EOF цель ещё не пересечена, hold-last — это ``current``."""

        if self._current is not None:
            return self._current

        if self._last_seen is not None:
            return self._last_seen

        raise InvalidVideoError("Video stream contains no decodable frames")

    def resolve_for_timestamp(self, target_ms: int) -> _FrameSlot:
        """Возвращает кадр для `target_ms` с семантикой hold-last."""

        if self._should_seek(target_ms):
            self._try_seek(target_ms)

        if self._current is not None:
            if self._current.timestamp_ms == target_ms:
                self._prev = self._current
                return self._current

            if self._current.timestamp_ms > target_ms:
                return self._hold_slot()

            self._prev = self._current

        while True:
            slot = self._next_slot()

            if slot is None:
                if self._just_seeked:
                    # После seek не удалось прочитать ни одного кадра - сбрасываем seek и идём с начала.
                    self._seek_enabled = False
                    _check_cancelled(self._cancelled)
                    self._open_stream()
                    continue

                last = self._last_decoded_slot()
                self._prev = last
                return last

            if slot.timestamp_ms == target_ms:
                self._prev = slot
                return slot

            if slot.timestamp_ms > target_ms:
                return self._hold_slot(fallback=slot)

    def close(self) -> None:
        self._prev = None
        self._current = None
        self._last_seen = None
        self._decode_iter = iter(())
        self._stack.close()


class PyAvVideoDecoder:
    def __init__(self, config: PyAvConfig) -> None:
        self._config = config

    def _open(self, stack: ExitStack, source: Path, stream_index: int) -> tuple[InputContainer, VideoStream]:
        container = stack.enter_context(
            av.open(
                str(source),
                mode="r",
                options={"protocol_whitelist": "file", "format_whitelist": _ALLOWED_FORMATS},
            )
        )

        stream = _resolve_stream(container, stream_index)
        codec = stream.codec_context

        if codec is None:
            raise InvalidVideoError("Video codec context is unavailable")

        if codec.width > 0 and codec.height > 0:
            _validate_dimensions(codec.width, codec.height, self._config)

        codec.thread_count = self._config.decoder_threads
        codec.thread_type = "AUTO"
        codec.options = {**codec.options, "max_pixels": str(self._config.max_frame_pixels), "err_detect": "explode"}

        return container, stream

    @contextmanager
    def candidates(  # noqa: C901
        self,
        source: Path,
        *,
        stream_index: int,
        origin_us: int,
        start_ms: int,
        end_ms: int | None,
        interval_ms: int,
        thumbnail_side: int,
        cancelled: Callable[[], bool] | None = None,
    ) -> Iterator[Iterator[FrameCandidate]]:
        if stream_index < 0:
            raise ValueError("Invalid stream index")

        if start_ms < 0:
            raise ValueError("Invalid start timestamp")

        if end_ms is not None and end_ms <= start_ms:
            raise ValueError("Invalid time range")

        if interval_ms <= 0:
            raise ValueError("Invalid sampling interval")

        if not (1 <= thumbnail_side <= self._config.max_thumbnail_side):
            raise ValueError("Invalid thumbnail size")

        _check_cancelled(cancelled)
        source = _resolve_source(source, self._config)

        try:
            with ExitStack() as stack:
                container, stream = self._open(stack, source, stream_index)

                if self._config.seek_enabled and start_ms > 0:
                    try:
                        positioned = _seek(container, stream, origin_us=origin_us, start_ms=start_ms)
                    except av.FFmpegError:
                        positioned = False

                    if not positioned:
                        stack.close()
                        _check_cancelled(cancelled)
                        container, stream = self._open(stack, source, stream_index)

                iterator = self._iter_candidates(
                    container,
                    stream,
                    origin_us=origin_us,
                    start_ms=start_ms,
                    end_ms=end_ms,
                    interval_ms=interval_ms,
                    thumbnail_side=thumbnail_side,
                    cancelled=cancelled,
                )

                with closing(iterator):
                    yield iterator

        except av.InvalidDataError:
            raise InvalidVideoError("Invalid or corrupted video data") from None

        except av.FFmpegError:
            raise VideoDecodingError("FFmpeg video decoding failed") from None

    def _iter_candidates(
        self,
        container: InputContainer,
        stream: VideoStream,
        *,
        origin_us: int,
        start_ms: int,
        end_ms: int | None,
        interval_ms: int,
        thumbnail_side: int,
        cancelled: Callable[[], bool] | None,
    ) -> Generator[FrameCandidate]:
        config = self._config

        thumbnail_reformatter = VideoReformatter()
        image_reformatter = VideoReformatter()

        sar = _to_fraction(stream.sample_aspect_ratio)
        sample_aspect_ratio = sar if sar else Fraction(1)

        next_sample_ms = start_ms
        previous_timestamp_ms: int | None = None

        for decoded_count, frame in enumerate(container.decode(stream), start=1):
            _check_cancelled(cancelled)

            if decoded_count > config.max_decoded_frames:
                raise VideoLimitExceededError("Decoded frame count exceeds configured limit")

            if not isinstance(frame, VideoFrame):
                raise VideoDecodingError("Unexpected decoded frame type")

            if frame.is_corrupt:
                raise InvalidVideoError("Corrupted video frame")

            _validate_dimensions(frame.width, frame.height, config)

            timestamp_ms = normalize_timestamp_ms(frame.pts, _to_fraction(frame.time_base), origin_us=origin_us)

            if previous_timestamp_ms is not None and timestamp_ms < previous_timestamp_ms:
                raise InvalidVideoTimestampError("Non-monotonic video timestamps")

            previous_timestamp_ms = timestamp_ms

            if end_ms is not None and timestamp_ms >= end_ms:
                break

            if timestamp_ms < next_sample_ms:
                continue

            next_sample_ms = start_ms + ((timestamp_ms - start_ms) // interval_ms + 1) * interval_ms

            if frame.color_trc in _HDR_TRANSFER_CHARACTERISTICS:
                raise UnsupportedVideoError("HDR video requires tone mapping")

            if frame.interlaced_frame:
                raise UnsupportedVideoError("Interlaced video requires deinterlacing")

            geometry = _resolve_geometry(frame, sample_aspect_ratio=sample_aspect_ratio, config=config)
            signature = _build_signature(
                frame,
                geometry,
                reformatter=thumbnail_reformatter,
                thumbnail_side=thumbnail_side,
                threads=config.reformat_threads,
            )

            _check_cancelled(cancelled)

            with _frame_candidate(
                frame,
                timestamp_ms=timestamp_ms,
                signature=signature,
                geometry=geometry,
                reformatter=image_reformatter,
                config=config,
                cancelled=cancelled,
            ) as candidate:
                yield candidate

    def _iter_extracted_frames(
        self,
        source: Path,
        *,
        stream_index: int,
        origin_us: int,
        timestamps_ms: tuple[int, ...],
        max_side: int,
        image_format: Literal["png", "jpeg"],
        jpeg_quality: int,
        jpeg_subsample: Literal["444"],
        cancelled: Callable[[], bool] | None,
    ) -> Generator[DecodedVideoFrame]:
        """Потоково извлекает кадры по отсортированным меткам времени за один проход."""

        reformatter = VideoReformatter()

        cache = _EncodedFrameCache()
        cursor = _ExtractionCursor(
            self,
            source,
            stream_index=stream_index,
            origin_us=origin_us,
            cancelled=cancelled,
        )

        try:
            for target_ms in timestamps_ms:
                _check_cancelled(cancelled)

                slot = cursor.resolve_for_timestamp(target_ms)
                image = self._materialize_extracted_slot(
                    slot,
                    sample_aspect_ratio=cursor.sample_aspect_ratio,
                    reformatter=reformatter,
                    max_side=max_side,
                    image_format=image_format,
                    jpeg_quality=jpeg_quality,
                    jpeg_subsample=jpeg_subsample,
                    cache=cache,
                )

                yield DecodedVideoFrame(requested_ms=target_ms, actual_ms=slot.timestamp_ms, image=image)
        finally:
            cache.clear()
            cursor.close()

    def _materialize_extracted_slot(
        self,
        slot: _FrameSlot,
        *,
        sample_aspect_ratio: Fraction,
        reformatter: VideoReformatter,
        max_side: int,
        image_format: Literal["png", "jpeg"],
        jpeg_quality: int,
        jpeg_subsample: Literal["444"],
        cache: _EncodedFrameCache,
    ) -> PreparedImage:
        """Нормализует геометрию, рендерит RGB и кодирует кадр в PNG/JPEG с кэшированием."""

        if (cached := cache.get(slot)) is not None:
            return cached

        geometry = _resolve_geometry(
            slot.frame,
            sample_aspect_ratio=sample_aspect_ratio,
            config=self._config,
        )
        rgb = _render_rgb(
            slot.frame,
            geometry,
            reformatter=reformatter,
            max_side=max_side,
            threads=self._config.reformat_threads,
        )
        encoded = _encode_image(
            rgb,
            image_format=image_format,
            png_compression=self._config.png_compression,
            max_image_bytes=self._config.max_image_bytes,
            jpeg_quality=jpeg_quality,
            jpeg_subsample=jpeg_subsample,
        )
        cache.put(slot, encoded)
        return encoded

    @contextmanager
    def extract_frames(
        self,
        source: Path,
        *,
        stream_index: int,
        origin_us: int,
        timestamps_ms: tuple[int, ...],
        max_side: int,
        image_format: Literal["png", "jpeg"],
        jpeg_quality: int = 90,
        jpeg_subsample: Literal["444"] = "444",
        cancelled: Callable[[], bool] | None = None,
    ) -> Iterator[Iterator[DecodedVideoFrame]]:
        """Извлекает кадры по timestamps за один проход с семантикой hold-last."""

        _validate_extraction_args(
            stream_index=stream_index,
            timestamps_ms=timestamps_ms,
            max_side=max_side,
            jpeg_quality=jpeg_quality,
            jpeg_subsample=jpeg_subsample,
        )
        _check_cancelled(cancelled)
        source = _resolve_source(source, self._config)

        try:
            iterator = self._iter_extracted_frames(
                source,
                stream_index=stream_index,
                origin_us=origin_us,
                timestamps_ms=timestamps_ms,
                max_side=max_side,
                image_format=image_format,
                jpeg_quality=jpeg_quality,
                jpeg_subsample=jpeg_subsample,
                cancelled=cancelled,
            )

            with closing(iterator):
                yield iterator

        except av.InvalidDataError:
            raise InvalidVideoError("Invalid or corrupted video data") from None

        except av.FFmpegError:
            raise VideoDecodingError("FFmpeg video decoding failed") from None


__all__ = ["PyAvVideoDecoder"]
