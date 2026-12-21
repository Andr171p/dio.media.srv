from typing import TypedDict

import asyncio
import contextlib
import stat
from decimal import Decimal, InvalidOperation
from fractions import Fraction
from pathlib import Path

import anyio
from pydantic import BaseModel, Field, ValidationError

from src.application.video.exceptions import InvalidVideoError, UnsupportedVideoError, VideoLimitExceededError
from src.application.video.probe import AudioStream, VideoInfo, VideoStream
from src.infra.ffmpeg.config import FFprobeLimits, MediaToolsConfig


class VideoProbeError(RuntimeError):
    pass


_FORMATS = "mov,mp4,m4a,3gp,3g2,mj2,matroska,webm,avi,mpegts"
_ENTRIES = (
    "format=format_name,start_time,duration:"
    "stream=index,codec_type,codec_name,width,height,start_time,duration,"
    "avg_frame_rate,sample_rate,channels:"
    "stream_disposition=default,attached_pic"
)


class _StreamFields(TypedDict):
    index: int
    codec: str
    start_us: int | None
    duration_us: int | None
    is_default: bool


class _Disposition(BaseModel):
    default: int = 0
    attached_pic: int = 0


class _Stream(BaseModel):
    index: int = Field(ge=0)
    codec_type: str
    codec_name: str | None = None
    width: int | None = None
    height: int | None = None
    avg_frame_rate: str | None = None
    sample_rate: str | None = None
    channels: int | None = None
    start_time: str | None = None
    duration: str | None = None
    disposition: _Disposition = Field(default_factory=_Disposition)


class _Format(BaseModel):
    format_name: str
    start_time: str | None = None
    duration: str | None = None


class _ProbePayload(BaseModel):
    format: _Format
    streams: list[_Stream]


def _to_us(raw: str | None) -> int | None:
    if raw is None or raw == "N/A":
        return None

    try:
        number = Decimal(raw)

        if not number.is_finite() or abs(number) > Decimal("1e12"):
            raise ValueError("Invalid timestamp")

        return int(number * 1_000_000)
    except (InvalidOperation, ValueError, OverflowError):
        raise InvalidVideoError("Invalid media timestamp") from None


def _duration_us(raw: str | None) -> int | None:
    return duration if (duration := _to_us(raw)) is not None and duration > 0 else None


def _fps(raw: str | None) -> Fraction | None:
    if raw is None or raw in {"N/A", "0/0"}:
        return None

    try:
        rate = Fraction(raw)
    except (ValueError, ZeroDivisionError):
        raise InvalidVideoError("Invalid average frame rate") from None

    return rate if rate > 0 else None


def _map_info(payload: _ProbePayload, *, limits: FFprobeLimits) -> VideoInfo:  # noqa: C901
    if len(payload.streams) > limits.max_streams:
        raise VideoLimitExceededError("Too many media streams")

    ids = [stream.index for stream in payload.streams]
    if len(ids) != len(set(ids)):
        raise InvalidVideoError("Duplicate stream index")

    videos: list[VideoStream] = []
    audios: list[AudioStream] = []

    for stream in payload.streams:
        if stream.codec_type not in {"video", "audio"} or stream.disposition.attached_pic:
            continue

        if not stream.codec_name or stream.codec_name == "unknown":
            continue

        common = _StreamFields(
            index=stream.index,
            codec=stream.codec_name,
            start_us=_to_us(stream.start_time),
            duration_us=_duration_us(stream.duration),
            is_default=bool(stream.disposition.default),
        )

        if stream.codec_type == "video":
            if not stream.width or not stream.height or min(stream.width, stream.height) < 1:
                continue

            videos.append(
                VideoStream(
                    **common,
                    width=stream.width,
                    height=stream.height,
                    average_fps=_fps(stream.avg_frame_rate),
                )
            )

        else:
            try:
                sample_rate = int(stream.sample_rate or "")
            except ValueError:
                continue

            if sample_rate <= 0 or not stream.channels or stream.channels <= 0:
                continue

            audios.append(AudioStream(**common, sample_rate=sample_rate, channels=stream.channels))

    if not videos:
        raise UnsupportedVideoError("No usable video stream")

    streams: list[VideoStream | AudioStream] = [*videos, *audios]
    format_start = _to_us(payload.format.start_time)
    starts = [val for val in [format_start, *(s.start_us for s in streams)] if val is not None]

    if not starts:
        raise UnsupportedVideoError("Media timeline origin is unavailable")

    origin = min(starts)

    ends = [s.start_us + s.duration_us for s in streams if s.start_us is not None and s.duration_us is not None]
    format_duration = _duration_us(payload.format.duration)

    if format_duration is not None:
        ends.append((format_start if format_start is not None else origin) + format_duration)

    if not ends or (duration := max(ends) - origin) <= 0:
        raise UnsupportedVideoError("Media duration is unavailable")

    duration_ms = (duration + 999) // 1000
    if duration_ms > limits.max_duration_ms:
        raise VideoLimitExceededError("Media duration exceeds configured limit")

    return VideoInfo(
        formats=tuple(payload.format.format_name.split(",")),
        origin_us=origin,
        duration_ms=duration_ms,
        video_streams=tuple(videos),
        audio_streams=tuple(audios),
    )


async def _read_bounded(reader: asyncio.StreamReader, maximum: int, *, chunk_size: int = 64 * 1024) -> bytes:
    data = bytearray()

    while chunk := await reader.read(chunk_size):
        if len(data) + len(chunk) > maximum:
            raise VideoLimitExceededError("FFprobe output exceeds configured limit")

        data.extend(chunk)

    return bytes(data)


async def _run_probe(args: tuple[str, ...], *, limits: FFprobeLimits) -> bytes:
    try:
        process = await asyncio.create_subprocess_exec(
            *args,
            stdin=asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.DEVNULL,
        )
    except OSError:
        raise VideoProbeError("Unable to start FFprobe") from None

    if process.stdout is None:
        raise VideoProbeError("FFprobe stdout pipe was not created")

    completed = False

    try:
        async with asyncio.timeout(limits.timeout_seconds):
            output = await _read_bounded(process.stdout, limits.max_output_bytes)
            return_code = await process.wait()

        completed = True

        if return_code != 0:
            raise InvalidVideoError("FFprobe could not inspect the media")

        return output
    except TimeoutError:
        raise VideoProbeError("FFprobe timed out") from None
    finally:
        if not completed:
            if process.returncode is None:
                with contextlib.suppress(ProcessLookupError):
                    process.kill()

            await process.communicate()


class FFprobeVideoProber:
    def __init__(self, config: MediaToolsConfig) -> None:
        self._config = config

    async def probe(self, source: Path) -> VideoInfo:
        path = await anyio.Path(source).resolve()

        try:
            metadata = await path.stat()
        except OSError:
            raise VideoProbeError("Local media source cannot be accessed") from None

        limits = self._config.ffprobe.limits

        if not stat.S_ISREG(metadata.st_mode) or metadata.st_size <= 0:
            raise InvalidVideoError("Expected a nonempty local media file")
        if metadata.st_size > limits.max_source_bytes:
            raise VideoLimitExceededError("Media source exceeds configured limit")

        output = await _run_probe(
            (
                self._config.ffprobe.path,
                "-v",
                "error",
                "-protocol_whitelist",
                "file",
                "-format_whitelist",
                _FORMATS,
                "-max_streams",
                str(limits.max_streams),
                "-max_alloc",
                str(limits.max_allocation_bytes),
                "-probesize",
                str(limits.probe_bytes),
                "-analyzeduration",
                str(limits.analyze_us),
                "-show_entries",
                _ENTRIES,
                "-of",
                "json",
                "-i",
                str(path),
            ),
            limits=limits,
        )

        try:
            payload = _ProbePayload.model_validate_json(output)
        except ValidationError:
            raise InvalidVideoError("Invalid FFprobe metadata") from None

        return _map_info(payload, limits=limits)


__all__ = ["FFprobeVideoProber"]
