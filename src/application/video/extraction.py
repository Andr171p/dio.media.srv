"""Извлечение кадров по timestamps: decode, hold-last и немедленная запись на диск."""

from typing import Literal

import hashlib
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from src.application.images.dtos import ImageMimeType

from .exceptions import (
    InvalidVideoError,
    InvalidVideoTimestampError,
    UnsupportedVideoError,
    VideoDecodingCancelledError,
    VideoLimitExceededError,
)
from .frame_extractor import VideoFrameExtractor
from .probe import VideoInfo
from .track_selection import select_video_stream


@dataclass(frozen=True, slots=True)
class LocalExtractedFrame:
    requested_ms: int
    actual_ms: int

    path: Path
    sha256: str
    size_bytes: int

    width: int
    height: int


@dataclass(frozen=True, slots=True)
class LocalExtractedFrames:
    frames: tuple[LocalExtractedFrame, ...]

    duration_ms: int
    video_stream_index: int
    total_bytes: int


def _require_extractable(info: VideoInfo, timestamps_ms: tuple[int, ...], max_total_bytes: int) -> None:
    if max_total_bytes <= 0:
        raise ValueError("Invalid workspace limit")

    if info.duration_ms <= 0:
        raise UnsupportedVideoError("Video duration is unavailable")

    if timestamps_ms[-1] > info.duration_ms:
        raise InvalidVideoTimestampError("Requested timestamp exceeds video duration")


def _content_type(image_format: Literal["png", "jpeg"]) -> ImageMimeType:
    return "image/jpeg" if image_format == "jpeg" else "image/png"


def extract_and_write_frames(
    source: Path,
    directory: Path,
    *,
    info: VideoInfo,
    stream_index: int | None,
    timestamps_ms: tuple[int, ...],
    max_side: int,
    image_format: Literal["png", "jpeg"],
    extractor: VideoFrameExtractor,
    max_total_bytes: int,
    jpeg_quality: int = 90,
    jpeg_subsample: Literal["444"] = "444",
    cancelled: Callable[[], bool] | None = None,
) -> LocalExtractedFrames:
    """Извлекает кадры потоком и сразу пишет каждый файл на диск.

    Изображения не накапливаются в памяти: после записи байты кадра можно освободить.
    """

    _require_extractable(info, timestamps_ms, max_total_bytes)
    stream = select_video_stream(info, index=stream_index)
    content_type = _content_type(image_format)
    extension = "jpg" if image_format == "jpeg" else "png"
    frames: list[LocalExtractedFrame] = []
    total_bytes = 0

    def _check_cancelled() -> None:
        if cancelled is not None and cancelled():
            raise VideoDecodingCancelledError("Video frame extraction cancelled")

    _check_cancelled()

    with extractor.extract_frames(
        source,
        stream_index=stream.index,
        origin_us=info.origin_us,
        timestamps_ms=timestamps_ms,
        max_side=max_side,
        image_format=image_format,
        jpeg_quality=jpeg_quality,
        jpeg_subsample=jpeg_subsample,
        cancelled=cancelled,
    ) as decoded:
        for frame in decoded:
            _check_cancelled()

            expected_requested = timestamps_ms[len(frames)] if len(frames) < len(timestamps_ms) else None
            if frame.requested_ms != expected_requested:
                raise InvalidVideoError("Extracted timestamps do not match the request")

            if frame.image.mime_type != content_type:
                raise ValueError("Unexpected encoded frame format")

            size = len(frame.image.content)
            if total_bytes + size > max_total_bytes:
                raise VideoLimitExceededError("Extracted frames exceed workspace limit")

            path = directory / f"{frame.requested_ms}.{extension}"
            digest = hashlib.sha256(frame.image.content).hexdigest()

            with path.open("xb") as file:
                file.write(frame.image.content)

            frames.append(
                LocalExtractedFrame(
                    requested_ms=frame.requested_ms,
                    actual_ms=frame.actual_ms,
                    path=path,
                    sha256=digest,
                    size_bytes=size,
                    width=frame.image.width,
                    height=frame.image.height,
                )
            )
            total_bytes += size
            del frame

    if len(frames) != len(timestamps_ms):
        raise InvalidVideoError("Extractor returned an incomplete frame set")

    return LocalExtractedFrames(
        frames=tuple(frames),
        duration_ms=info.duration_ms,
        video_stream_index=stream.index,
        total_bytes=total_bytes,
    )
