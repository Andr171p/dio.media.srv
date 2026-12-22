"""Логика выбора дорожек видео потока (аудио, видео)."""

from collections.abc import Callable, Sequence

from .exceptions import UnsupportedVideoError
from .probe import AudioStream, VideoInfo, VideoStream


def _select[S: (VideoStream, AudioStream)](
    streams: Sequence[S],
    *,
    index: int | None,
    kind: str,
    key: Callable[[S], tuple[int, ...]],
) -> S:
    if index is not None:
        for stream in streams:
            if stream.index == index:
                return stream

        raise UnsupportedVideoError(f"Requested {kind} stream {index} is unavailable")

    if not streams:
        raise UnsupportedVideoError(f"No usable {kind} stream")

    return min(streams, key=key)


def select_video_stream(info: VideoInfo, *, index: int | None = None) -> VideoStream:
    """Default-дорожка, затем наибольшее число пикселей: муксеры часто помечают default все дорожки
    (вебкамера 640x360 и демонстрация экрана 1920x1080), а основной поток обычно самый крупный.
    """

    return _select(
        info.video_streams,
        index=index,
        kind="video",
        key=lambda s: (not s.is_default, -(s.width * s.height), s.index),
    )


def select_audio_stream(info: VideoInfo, *, index: int | None = None) -> AudioStream:
    """Без перевеса по каналам/частоте: в мультиязычных контейнерах первая дорожка обычно основная,
    а 5.1-дорожка может оказаться переводом (для ASR сигнал всё равно сводится в 16 kHz mono).
    """

    return _select(
        info.audio_streams,
        index=index,
        kind="audio",
        key=lambda s: (not s.is_default, s.index),
    )
