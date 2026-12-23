"""Гарантии отображения ffprobe JSON в ``VideoInfo`` (``_map_info``).

Обложка (attached picture) в списке видео-дорожек приводит к «анализу» статичной картинки вместо
видео; неверный origin/duration смещает все timestamps timeline и диапазоны audio slice;
пропущенные лимиты позволяют вредоносному контейнеру раздуть обработку.
"""

from typing import Any

import pytest

from src.application.video.exceptions import InvalidVideoError, UnsupportedVideoError, VideoLimitExceededError
from src.infra.ffmpeg.config import FFprobeLimits
from src.infra.ffmpeg.video.probe import _map_info, _ProbePayload

pytestmark = pytest.mark.unit


def _video(index: int, *, start: str = "0.000000", duration: str = "10.000000", **fields: Any) -> dict[str, Any]:
    return {
        "index": index,
        "codec_type": "video",
        "codec_name": "h264",
        "width": 1920,
        "height": 1080,
        "avg_frame_rate": "25/1",
        "start_time": start,
        "duration": duration,
        "disposition": {"default": 1, "attached_pic": 0},
    } | fields


def _cover_art(index: int) -> dict[str, Any]:
    return {
        "index": index,
        "codec_type": "video",
        "codec_name": "mjpeg",
        "width": 600,
        "height": 600,
        "avg_frame_rate": "0/0",
        "start_time": "0.000000",
        "duration": "10.000000",
        "disposition": {"default": 0, "attached_pic": 1},
    }


def _audio(index: int, *, start: str = "0.000000", duration: str = "10.000000") -> dict[str, Any]:
    return {
        "index": index,
        "codec_type": "audio",
        "codec_name": "aac",
        "sample_rate": "48000",
        "channels": 2,
        "start_time": start,
        "duration": duration,
        "disposition": {"default": 1, "attached_pic": 0},
    }


def _payload(*streams: dict[str, Any], start: str = "0.000000", duration: str = "10.000000") -> _ProbePayload:
    return _ProbePayload.model_validate(
        {
            "format": {"format_name": "mov,mp4,m4a,3gp,3g2,mj2", "start_time": start, "duration": duration},
            "streams": list(streams),
        },
    )


def test_cover_art_stream_is_excluded_from_video_streams() -> None:
    payload = _payload(_video(0), _audio(1), _cover_art(2))

    info = _map_info(payload, limits=FFprobeLimits())

    assert [stream.index for stream in info.video_streams] == [0]
    assert [stream.index for stream in info.audio_streams] == [1]


def test_mapping_fails_when_only_cover_art_is_present() -> None:
    payload = _payload(_audio(0), _cover_art(1))

    with pytest.raises(UnsupportedVideoError, match="No usable video stream"):
        _map_info(payload, limits=FFprobeLimits())


def test_origin_is_earliest_start_and_duration_spans_latest_end() -> None:
    payload = _payload(
        _video(0, start="0.500000", duration="10.000000"),
        _audio(1, start="0.480000", duration="10.120000"),
        start="0.480000",
        duration="10.000000",
    )

    info = _map_info(payload, limits=FFprobeLimits())

    assert info.origin_us == 480_000
    assert info.duration_ms == 10_120


def test_negative_start_time_becomes_negative_origin() -> None:
    payload = _payload(
        _video(0, start="-0.042000", duration="5.000000"),
        start="-0.042000",
        duration="5.042000",
    )

    info = _map_info(payload, limits=FFprobeLimits())

    assert info.origin_us == -42_000
    assert info.duration_ms == 5_042
    assert info.video_streams[0].start_us == -42_000


def test_mapping_fails_when_stream_indexes_are_duplicated() -> None:
    payload = _payload(_video(0), _audio(0))

    with pytest.raises(InvalidVideoError, match="Duplicate stream index"):
        _map_info(payload, limits=FFprobeLimits())


def test_mapping_fails_when_stream_count_exceeds_limit() -> None:
    payload = _payload(_video(0), _audio(1), _audio(2))

    with pytest.raises(VideoLimitExceededError, match="Too many media streams"):
        _map_info(payload, limits=FFprobeLimits(max_streams=2))


def test_mapping_fails_when_duration_exceeds_limit() -> None:
    payload = _payload(_video(0, duration="10.001000"), duration="10.001000")

    with pytest.raises(VideoLimitExceededError, match="duration exceeds"):
        _map_info(payload, limits=FFprobeLimits(max_duration_ms=10_000))
