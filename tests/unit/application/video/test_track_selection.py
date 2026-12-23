"""Гарантии детерминированного выбора видео/аудио дорожки.

Недетерминированный или неверный выбор означает анализ не той дорожки (обложка, второстепенный
ракурс, комментарий вместо основной речи) и расхождение между повторными preparation одной job.
"""

from collections.abc import Callable
from fractions import Fraction

import pytest

from src.application.video.exceptions import UnsupportedVideoError
from src.application.video.probe import AudioStream, VideoInfo, VideoStream
from src.application.video.track_selection import select_audio_stream, select_video_stream

pytestmark = pytest.mark.unit


def _video(index: int, *, is_default: bool = False, width: int = 1280, height: int = 720) -> VideoStream:
    return VideoStream(
        index=index,
        codec="h264",
        width=width,
        height=height,
        average_fps=Fraction(25),
        start_us=0,
        duration_us=10_000_000,
        is_default=is_default,
    )


def _audio(index: int, *, is_default: bool = False) -> AudioStream:
    return AudioStream(
        index=index,
        codec="aac",
        sample_rate=48_000,
        channels=2,
        start_us=0,
        duration_us=10_000_000,
        is_default=is_default,
    )


def _info(videos: tuple[VideoStream, ...] = (), audios: tuple[AudioStream, ...] = ()) -> VideoInfo:
    return VideoInfo(
        formats=("mov", "mp4"),
        origin_us=0,
        duration_ms=10_000,
        video_streams=videos,
        audio_streams=audios,
    )


def test_explicit_index_selects_that_stream_over_default() -> None:
    info = _info(videos=(_video(0, is_default=True), _video(3)))

    stream = select_video_stream(info, index=3)

    assert stream.index == 3


def test_explicit_audio_index_selects_that_stream_over_default() -> None:
    info = _info(audios=(_audio(1, is_default=True), _audio(2)))

    stream = select_audio_stream(info, index=2)

    assert stream.index == 2


def test_selection_fails_when_explicit_index_is_unavailable() -> None:
    info = _info(videos=(_video(0, is_default=True),))

    with pytest.raises(UnsupportedVideoError, match="Requested video stream 5 is unavailable"):
        select_video_stream(info, index=5)


@pytest.mark.parametrize(
    ("select", "kind"),
    [
        pytest.param(select_video_stream, "video", id="video"),
        pytest.param(select_audio_stream, "audio", id="audio"),
    ],
)
def test_selection_fails_when_no_streams_of_kind(
    select: Callable[[VideoInfo], VideoStream | AudioStream],
    kind: str,
) -> None:
    info = _info()

    with pytest.raises(UnsupportedVideoError, match=f"No usable {kind} stream"):
        select(info)


def test_default_disposition_wins_over_lower_index() -> None:
    info = _info(videos=(_video(0), _video(2, is_default=True)))

    stream = select_video_stream(info)

    assert stream.index == 2


def test_lowest_index_wins_among_equally_default_streams() -> None:
    info = _info(audios=(_audio(4, is_default=True), _audio(1, is_default=True), _audio(2)))

    stream = select_audio_stream(info)

    assert stream.index == 1


@pytest.mark.parametrize("is_default", [False, True], ids=["non-default", "all-default"])
def test_larger_resolution_wins_among_equally_default_video_streams(is_default: bool) -> None:
    info = _info(
        videos=(
            _video(0, is_default=is_default, width=640, height=360),
            _video(1, is_default=is_default, width=1920, height=1080),
        )
    )

    stream = select_video_stream(info)

    assert stream.index == 1


def test_default_video_stream_wins_over_larger_non_default() -> None:
    info = _info(videos=(_video(0, width=3840, height=2160), _video(1, is_default=True, width=640, height=360)))

    stream = select_video_stream(info)

    assert stream.index == 1


def test_lowest_index_wins_among_video_streams_with_equal_resolution() -> None:
    info = _info(videos=(_video(3, width=1920, height=1080), _video(2, width=1920, height=1080)))

    stream = select_video_stream(info)

    assert stream.index == 2
