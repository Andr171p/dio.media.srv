"""Гарантия: ``PyAvVideoDecoder.extract_frames`` отдаёт кадры по hold-last PTS и корректному encode.

- точный PTS даёт ``requested_ms == actual_ms``, ненулевой размер и ожидаемый MIME;
- метка между двумя кадрами удерживает предыдущий кадр, а следующий точный PTS не теряется;
- запрос на последнем кадре и после него возвращает последний кадр, а не пустой поток;
- ``max_side`` уменьшает длинную сторону, JPEG и PNG кодируются с разными MIME, а
  ``jpeg_quality`` меняет байты одного и того же кадра;
- длинный прыжок не обязан декодировать префикс файла: лимита ``max_decoded_frames``
  хватает только при bounded decode;
- ``cancelled() is True`` поднимает ``VideoDecodingCancelledError``;
- MPEG-TS с поздней меткой всё ещё извлекается: неудачный seek не оставляет сломанный demuxer.

Провал означает неверные кадры для OCR/vision, пропуск пересечённого PTS, отказ на
конце записи, раздутый JPEG/не тот формат, полный decode часового видео ради одной
поздней метки, «залипшую» отмену или поломку извлечения из MPEG-TS.
"""

from typing import Literal

import math
import shutil
from collections.abc import Callable
from fractions import Fraction
from pathlib import Path

import pytest

from src.application.video.exceptions import VideoDecodingCancelledError
from src.application.video.frame_extractor import DecodedVideoFrame
from src.application.video.probe import VideoInfo
from src.infra.ffmpeg.video.probe import FFprobeVideoProber
from src.infra.video.decoders.av.config import PyAvConfig
from src.infra.video.decoders.av.decoder import PyAvVideoDecoder

_HAS_FFMPEG = shutil.which("ffmpeg") is not None and shutil.which("ffprobe") is not None

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(not _HAS_FFMPEG, reason="ffmpeg/ffprobe not installed"),
]

_PNG_MAGIC = b"\x89PNG\r\n\x1a\n"
_JPEG_MAGIC = b"\xff\xd8\xff"
_DEFAULT_MAX_SIDE = 1920
_SEEK_FRAME_BUDGET = 200
_LATE_MS = 42_000


def _frame_ms(pts: list[int], time_base: Fraction, origin_us: int) -> list[int]:
    return sorted({math.floor((value * time_base * 1_000_000 - origin_us) / 1000) for value in pts})


def _extract(
    decoder: PyAvVideoDecoder,
    source: Path,
    info: VideoInfo,
    timestamps_ms: tuple[int, ...],
    *,
    max_side: int = _DEFAULT_MAX_SIDE,
    image_format: Literal["png", "jpeg"] = "png",
    jpeg_quality: int = 90,
    cancelled: Callable[[], bool] | None = None,
) -> list[DecodedVideoFrame]:
    with decoder.extract_frames(
        source,
        stream_index=info.video_streams[0].index,
        origin_us=info.origin_us,
        timestamps_ms=timestamps_ms,
        max_side=max_side,
        image_format=image_format,
        jpeg_quality=jpeg_quality,
        cancelled=cancelled,
    ) as frames:
        return list(frames)


def _assert_image(frame: DecodedVideoFrame, *, mime_type: str, magic: bytes) -> None:
    assert frame.image.mime_type == mime_type
    assert frame.image.content.startswith(magic)
    assert frame.image.width > 0
    assert frame.image.height > 0


@pytest.fixture
def plain_clip(make_video: Callable[..., Path]) -> Path:
    return make_video("plain.mp4", duration_s=2, rate=10)


@pytest.fixture
def large_clip(make_video: Callable[..., Path]) -> Path:
    return make_video("large.mp4", duration_s=1, size="640x360", rate=10)


@pytest.fixture
def sparse_keyframe_clip(make_video: Callable[..., Path]) -> Path:
    return make_video(
        "sparse_gop.mp4",
        duration_s=60,
        size="160x90",
        rate=10,
        output_args=("-x264-params", "keyint=150:min-keyint=150:scenecut=0"),
    )


async def test_extracted_frame_matches_requested_pts_when_timestamp_exists(
    plain_clip: Path,
    prober: FFprobeVideoProber,
    decoder: PyAvVideoDecoder,
    frame_pts: Callable[[Path], tuple[Fraction, list[int]]],
) -> None:
    info = await prober.probe(plain_clip)
    time_base, pts = frame_pts(plain_clip)
    requested_ms = _frame_ms(pts, time_base, info.origin_us)[3]

    collected = _extract(decoder, plain_clip, info, (requested_ms,))

    assert len(collected) == 1
    frame = collected[0]
    assert frame.requested_ms == requested_ms
    assert frame.actual_ms == requested_ms
    _assert_image(frame, mime_type="image/png", magic=_PNG_MAGIC)


async def test_hold_last_returns_preceding_frame_when_timestamp_falls_between_pts(
    plain_clip: Path,
    prober: FFprobeVideoProber,
    decoder: PyAvVideoDecoder,
    frame_pts: Callable[[Path], tuple[Fraction, list[int]]],
) -> None:
    info = await prober.probe(plain_clip)
    time_base, pts = frame_pts(plain_clip)
    earlier_ms, later_ms = _frame_ms(pts, time_base, info.origin_us)[:2]
    assert later_ms - earlier_ms > 1
    midpoint_ms = earlier_ms + (later_ms - earlier_ms) // 2

    collected = _extract(decoder, plain_clip, info, (midpoint_ms,))

    assert collected[0].requested_ms == midpoint_ms
    assert collected[0].actual_ms == earlier_ms
    assert collected[0].actual_ms != later_ms


async def test_next_exact_pts_is_returned_when_previous_request_crossed_that_frame(
    plain_clip: Path,
    prober: FFprobeVideoProber,
    decoder: PyAvVideoDecoder,
    frame_pts: Callable[[Path], tuple[Fraction, list[int]]],
) -> None:
    info = await prober.probe(plain_clip)
    time_base, pts = frame_pts(plain_clip)
    earlier_ms, later_ms = _frame_ms(pts, time_base, info.origin_us)[:2]
    midpoint_ms = earlier_ms + (later_ms - earlier_ms) // 2

    collected = _extract(decoder, plain_clip, info, (midpoint_ms, later_ms))

    assert [frame.requested_ms for frame in collected] == [midpoint_ms, later_ms]
    assert collected[0].actual_ms == earlier_ms
    assert collected[1].actual_ms == later_ms


@pytest.mark.parametrize("offset_ms", [0, 50], ids=["at-last-pts", "after-last-pts"])
async def test_last_frame_is_returned_when_timestamp_is_at_or_after_last_pts(
    offset_ms: int,
    plain_clip: Path,
    prober: FFprobeVideoProber,
    decoder: PyAvVideoDecoder,
    frame_pts: Callable[[Path], tuple[Fraction, list[int]]],
) -> None:
    info = await prober.probe(plain_clip)
    time_base, pts = frame_pts(plain_clip)
    last_ms = _frame_ms(pts, time_base, info.origin_us)[-1]
    requested_ms = last_ms + offset_ms
    assert requested_ms <= info.duration_ms

    collected = _extract(decoder, plain_clip, info, (requested_ms,))

    assert collected[0].requested_ms == requested_ms
    assert collected[0].actual_ms == last_ms
    _assert_image(collected[0], mime_type="image/png", magic=_PNG_MAGIC)


async def test_extracted_frame_fits_max_side_when_source_is_larger(
    large_clip: Path,
    prober: FFprobeVideoProber,
    decoder: PyAvVideoDecoder,
) -> None:
    info = await prober.probe(large_clip)
    max_side = 256

    collected = _extract(decoder, large_clip, info, (0,), max_side=max_side)

    frame = collected[0]
    assert max(frame.image.width, frame.image.height) <= max_side
    assert max(frame.image.width, frame.image.height) < max(info.video_streams[0].width, info.video_streams[0].height)


@pytest.mark.parametrize(
    ("image_format", "mime_type", "magic"),
    [("jpeg", "image/jpeg", _JPEG_MAGIC), ("png", "image/png", _PNG_MAGIC)],
    ids=["jpeg", "png"],
)
async def test_encoded_mime_matches_requested_image_format(
    image_format: Literal["jpeg", "png"],
    mime_type: str,
    magic: bytes,
    plain_clip: Path,
    prober: FFprobeVideoProber,
    decoder: PyAvVideoDecoder,
) -> None:
    info = await prober.probe(plain_clip)

    collected = _extract(decoder, plain_clip, info, (0,), image_format=image_format)

    _assert_image(collected[0], mime_type=mime_type, magic=magic)


async def test_jpeg_bytes_differ_when_quality_changes(
    plain_clip: Path,
    prober: FFprobeVideoProber,
    decoder: PyAvVideoDecoder,
) -> None:
    info = await prober.probe(plain_clip)

    low = _extract(decoder, plain_clip, info, (0,), image_format="jpeg", jpeg_quality=40)
    high = _extract(decoder, plain_clip, info, (0,), image_format="jpeg", jpeg_quality=95)

    assert low[0].image.content != high[0].image.content
    assert low[0].image.mime_type == high[0].image.mime_type == "image/jpeg"


async def test_late_timestamp_extracts_within_decoded_frame_budget_when_clip_is_long(
    sparse_keyframe_clip: Path,
    prober: FFprobeVideoProber,
) -> None:
    info = await prober.probe(sparse_keyframe_clip)
    decoder = PyAvVideoDecoder(PyAvConfig(max_decoded_frames=_SEEK_FRAME_BUDGET))
    assert info.duration_ms > _LATE_MS

    collected = _extract(decoder, sparse_keyframe_clip, info, (_LATE_MS,))

    assert collected[0].requested_ms == _LATE_MS
    assert collected[0].actual_ms <= _LATE_MS
    _assert_image(collected[0], mime_type="image/png", magic=_PNG_MAGIC)


async def test_extract_raises_cancelled_when_callback_is_true(
    plain_clip: Path,
    prober: FFprobeVideoProber,
    decoder: PyAvVideoDecoder,
) -> None:
    info = await prober.probe(plain_clip)

    with pytest.raises(VideoDecodingCancelledError):
        _extract(decoder, plain_clip, info, (0,), cancelled=lambda: True)


async def test_mpegts_late_timestamp_still_extracts(
    make_video: Callable[..., Path],
    prober: FFprobeVideoProber,
    decoder: PyAvVideoDecoder,
    frame_pts: Callable[[Path], tuple[Fraction, list[int]]],
) -> None:
    source = make_video(
        "late.ts",
        duration_s=20,
        size="160x90",
        rate=10,
        output_args=("-bf", "2", "-x264-params", "keyint=50:min-keyint=50:scenecut=0", "-f", "mpegts"),
    )
    info = await prober.probe(source)
    time_base, pts = frame_pts(source)
    real_ms = _frame_ms(pts, time_base, info.origin_us)
    requested_ms = next(timestamp for timestamp in real_ms if timestamp >= 12_300)

    collected = _extract(decoder, source, info, (requested_ms,))

    assert collected[0].requested_ms == requested_ms
    assert collected[0].actual_ms == requested_ms
    _assert_image(collected[0], mime_type="image/png", magic=_PNG_MAGIC)
