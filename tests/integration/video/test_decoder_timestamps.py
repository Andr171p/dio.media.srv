"""Гарантия: ``PyAvVideoDecoder`` выдаёт timestamps кандидатов по реальным PTS кадров.

Проверяется на VFR-клипах с B-кадрами (decode order != presentation order) и на контейнере
с ненулевым началом временной шкалы (MPEG-TS). Эталон — PTS кадров по данным ffprobe,
нормализованные относительно ``origin_us`` из ``FFprobeVideoProber``.

Провал означает, что кадры привязываются к неверному времени: OCR/vision-результаты и
транскрипт расходятся с видео, а сэмплирование пропускает или дублирует интервалы.
"""

import itertools
import math
import shutil
from collections.abc import Callable
from fractions import Fraction
from pathlib import Path

import av
import pytest

from src.infra.ffmpeg.video.probe import FFprobeVideoProber
from src.infra.video.decoders.av.decoder import PyAvVideoDecoder

_HAS_FFMPEG = shutil.which("ffmpeg") is not None and shutil.which("ffprobe") is not None

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(not _HAS_FFMPEG, reason="ffmpeg/ffprobe not installed"),
]

_INTERVAL_MS = 100

# Неравномерное прореживание 30 fps: интервалы между кадрами 33, 67 и 100 мс.
_VFR_SELECT = "select='not(mod(n\\,3))+eq(mod(n\\,7)\\,1)'"


def _expected_ms(pts: list[int], time_base: Fraction, origin_us: int) -> list[int]:
    return sorted(math.floor((value * time_base * 1_000_000 - origin_us) / 1000) for value in pts)


def _has_reordered_packets(source: Path) -> bool:
    with av.open(str(source)) as container:
        packets = [packet.pts for packet in container.demux(video=0) if packet.pts is not None]

    return packets != sorted(packets)


def _candidate_timestamps(decoder: PyAvVideoDecoder, source: Path, *, origin_us: int) -> list[int]:
    with decoder.candidates(
        source,
        stream_index=0,
        origin_us=origin_us,
        start_ms=0,
        end_ms=None,
        interval_ms=_INTERVAL_MS,
        thumbnail_side=128,
    ) as candidates:
        return [candidate.timestamp_ms for candidate in candidates]


@pytest.fixture
def vfr_clip(make_video: Callable[..., Path]) -> Path:
    clip = make_video(
        "vfr.mp4",
        duration_s=3,
        rate=30,
        video_filter=_VFR_SELECT,
        output_args=("-fps_mode", "vfr", "-bf", "2"),
    )
    assert _has_reordered_packets(clip), "clip must contain B-frames"

    return clip


async def test_candidates_are_real_frame_pts_when_video_is_vfr_with_b_frames(
    vfr_clip: Path,
    prober: FFprobeVideoProber,
    decoder: PyAvVideoDecoder,
    frame_pts: Callable[[Path], tuple[Fraction, list[int]]],
) -> None:
    info = await prober.probe(vfr_clip)
    time_base, pts = frame_pts(vfr_clip)
    real_ms = _expected_ms(pts, time_base, info.origin_us)
    assert len({b - a for a, b in itertools.pairwise(real_ms)}) > 1, "clip must be VFR"

    timestamps = _candidate_timestamps(decoder, vfr_clip, origin_us=info.origin_us)

    assert timestamps
    assert set(timestamps) <= set(real_ms)
    assert all(a < b for a, b in itertools.pairwise(timestamps))


async def test_first_frame_of_every_interval_is_sampled_when_video_is_vfr_with_b_frames(
    vfr_clip: Path,
    prober: FFprobeVideoProber,
    decoder: PyAvVideoDecoder,
    frame_pts: Callable[[Path], tuple[Fraction, list[int]]],
) -> None:
    info = await prober.probe(vfr_clip)
    time_base, pts = frame_pts(vfr_clip)
    first_per_interval: dict[int, int] = {}
    for timestamp in _expected_ms(pts, time_base, info.origin_us):
        first_per_interval.setdefault(timestamp // _INTERVAL_MS, timestamp)

    timestamps = _candidate_timestamps(decoder, vfr_clip, origin_us=info.origin_us)

    assert timestamps == sorted(first_per_interval.values())


async def test_timestamps_are_relative_to_origin_when_container_starts_at_nonzero_pts(
    make_video: Callable[..., Path],
    prober: FFprobeVideoProber,
    decoder: PyAvVideoDecoder,
    frame_pts: Callable[[Path], tuple[Fraction, list[int]]],
) -> None:
    clip = make_video("clip.ts", duration_s=2, rate=10, output_args=("-bf", "2", "-f", "mpegts"))
    info = await prober.probe(clip)
    time_base, pts = frame_pts(clip)
    assert info.origin_us > 0

    timestamps = _candidate_timestamps(decoder, clip, origin_us=info.origin_us)

    assert timestamps[0] == 0
    assert timestamps == _expected_ms(pts, time_base, info.origin_us)
