"""Логика выбора дорожек видео потока (аудио, видео)."""

from collections.abc import Sequence

from .exceptions import UnsupportedVideoError
from .probe import AudioStream, VideoInfo, VideoStream


def _select[S: (VideoStream, AudioStream)](streams: Sequence[S], *, index: int | None, kind: str) -> S:
    if index is not None:
        for stream in streams:
            if stream.index == index:
                return stream

        raise UnsupportedVideoError(f"Requested {kind} stream {index} is unavailable")

    if not streams:
        raise UnsupportedVideoError(f"No usable {kind} stream")

    return min(streams, key=lambda s: (not s.is_default, s.index))


def select_video_stream(info: VideoInfo, *, index: int | None = None) -> VideoStream:
    return _select(info.video_streams, index=index, kind="video")


def select_audio_stream(info: VideoInfo, *, index: int | None = None) -> AudioStream:
    return _select(info.audio_streams, index=index, kind="audio")
