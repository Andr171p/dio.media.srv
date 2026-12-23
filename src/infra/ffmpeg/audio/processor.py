from typing import Any

import json
from functools import partial
from pathlib import Path

import anyio

from src.application.audio.dtos import AudioChunk, AudioInfo
from src.application.audio.synchronization import AudioSlice
from src.infra.ffmpeg.audio.synchronization import (
    build_synchronized_audio_cmd,
    inspect_synchronized_wav,
    validate_audio_budget,
)
from src.infra.ffmpeg.config import MediaToolsConfig
from src.infra.ffmpeg.exceptions import FFmpegError
from src.infra.ffmpeg.utils import ms_to_seconds, run_process, run_process_to_file

_NORMALIZE_AF = "aresample=precision=28"


def _optional_str(value: object) -> str | None:
    return str(value).strip() or None if value is not None else None


def _optional_int(value: Any) -> int | None:
    if value is None or value == "N/A":
        return None

    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _validate_normalize_args(*, sample_rate: int, channels: int | None) -> None:
    if sample_rate <= 0:
        raise ValueError("sample_rate must be positive")

    if channels is not None and channels <= 0:
        raise ValueError("channels must be positive")


def _parse_probe(stdout: bytes) -> AudioInfo:
    try:
        payload = json.loads(stdout)
    except json.JSONDecodeError as exc:
        raise FFmpegError("ffprobe returned invalid JSON") from exc

    if not isinstance(payload, dict):
        raise FFmpegError("ffprobe output must be a JSON object")

    streams = payload.get("streams")
    if not isinstance(streams, list) or not streams:
        raise FFmpegError("no audio stream")

    stream = streams[0]
    if not isinstance(stream, dict):
        raise FFmpegError("ffprobe stream entry is invalid")

    fmt = payload.get("format")
    fmt_dict = fmt if isinstance(fmt, dict) else {}

    return _build_audio_info(stream, fmt_dict)


def _build_audio_info(stream: dict[str, Any], fmt: dict[str, Any]) -> AudioInfo:
    try:
        sample_rate = int(stream["sample_rate"])
        channels = int(stream["channels"])
        duration_s = float(fmt["duration"])
    except KeyError as exc:
        raise FFmpegError("ffprobe output is missing required audio fields") from exc
    except (TypeError, ValueError) as exc:
        raise FFmpegError("ffprobe output has invalid numeric audio fields") from exc

    if sample_rate <= 0 or channels <= 0 or duration_s < 0:
        raise FFmpegError("ffprobe returned invalid audio parameters")

    bit_rate = _optional_int(stream.get("bit_rate"))
    if bit_rate is None:
        bit_rate = _optional_int(fmt.get("bit_rate"))

    return AudioInfo(
        duration_ms=round(duration_s * 1000),
        sample_rate=sample_rate,
        channels=channels,
        codec=_optional_str(stream.get("codec_name")),
        bit_rate=bit_rate,
    )


class FFmpegAudioProcessor:
    def __init__(self, config: MediaToolsConfig) -> None:
        self._config = config

    async def probe(self, source: Path) -> AudioInfo:
        if not await anyio.Path(source).is_file():
            raise FileNotFoundError(f"Audio source not found: {source}")

        stdout, _ = await run_process(self._ffprobe_cmd(source), timeout=self._config.command_timeout)
        return _parse_probe(stdout)

    async def normalize(
        self,
        source: Path,
        target: Path,
        *,
        sample_rate: int = 16_000,
        channels: int | None = None,
    ) -> None:
        if not await anyio.Path(source).is_file():
            raise FileNotFoundError(f"Audio source not found: {source}")

        _validate_normalize_args(sample_rate=sample_rate, channels=channels)

        await run_process_to_file(
            self._normalize_cmd(source, sample_rate=sample_rate, channels=channels),
            target,
            timeout=self._config.command_timeout,
        )

    async def extract(self, source: Path, target: Path, chunk: AudioChunk) -> None:
        if not await anyio.Path(source).is_file():
            raise FileNotFoundError(f"Audio source not found: {source}")

        await run_process_to_file(self._extract_cmd(source, chunk), target, timeout=self._config.command_timeout)

    async def extract_synchronized(
        self,
        source: Path,
        target: Path,
        *,
        audio_slice: AudioSlice,
        max_output_bytes: int,
    ) -> AudioInfo:
        async_source, async_target = anyio.Path(source), anyio.Path(target)

        if not await async_source.is_file():
            raise FileNotFoundError(f"Audio source not found: {source}")

        if await async_source.resolve() == await async_target.resolve():
            raise ValueError("Source and destination must differ")

        validate_audio_budget(audio_slice, max_output_bytes=max_output_bytes)

        await run_process_to_file(
            build_synchronized_audio_cmd(self._config, source, audio_slice),
            target,
            timeout=self._config.command_timeout,
        )

        return await anyio.to_thread.run_sync(
            partial(
                inspect_synchronized_wav,
                target,
                audio_slice,
                max_output_bytes=max_output_bytes,
            ),
        )

    def _ffprobe_cmd(self, source: Path) -> list[str]:
        return [
            self._config.ffprobe.path,
            "-v",
            "error",
            "-select_streams",
            "a:0",
            "-show_entries",
            "stream=codec_name,sample_rate,channels,bit_rate:format=duration,bit_rate",
            "-of",
            "json",
            str(source),
        ]

    def _normalize_cmd(self, source: Path, *, sample_rate: int, channels: int | None) -> list[str]:
        command = [
            self._config.ffmpeg.path,
            "-hide_banner",
            "-nostdin",
            "-y",
            "-loglevel",
            "error",
            "-i",
            str(source),
            "-map",
            "0:a:0",
            "-vn",
            "-sn",
            "-dn",
        ]

        if channels is not None:
            command.extend(["-ac", str(channels)])

        command.extend(
            [
                "-ar",
                str(sample_rate),
                "-c:a",
                "pcm_s16le",
                "-af",
                _NORMALIZE_AF,
                "-threads",
                str(self._config.ffmpeg.threads),
            ]
        )
        return command

    def _extract_cmd(self, source: Path, chunk: AudioChunk) -> list[str]:
        start_s, end_s = ms_to_seconds(chunk.start_ms), ms_to_seconds(chunk.end_ms)
        audio_filter = f"atrim=start={start_s}:end={end_s},asetpts=PTS-STARTPTS"
        return [
            self._config.ffmpeg.path,
            "-hide_banner",
            "-nostdin",
            "-y",
            "-loglevel",
            "error",
            "-i",
            str(source),
            "-af",
            audio_filter,
            "-c:a",
            "pcm_s16le",
            "-threads",
            str(self._config.ffmpeg.threads),
        ]
