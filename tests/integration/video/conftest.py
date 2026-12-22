"""Синтетические медиа для интеграционных тестов видео-слоя.

Все клипы генерируются на лету через ``ffmpeg -f lavfi`` во временный каталог теста:
бинарные файлы в репозиторий не попадают, а параметры клипа видны прямо в тесте.
"""

from typing import Protocol

import json
import subprocess
from collections.abc import Callable, Sequence
from fractions import Fraction
from pathlib import Path

import pytest

from src.infra.ffmpeg.config import MediaToolsConfig
from src.infra.ffmpeg.video.probe import FFprobeVideoProber
from src.infra.video.decoders.av.config import PyAvConfig
from src.infra.video.decoders.av.decoder import PyAvVideoDecoder

_TOOL_TIMEOUT_S = 60

type RunFFmpeg = Callable[..., None]


class MakeVideo(Protocol):
    def __call__(
        self,
        name: str,
        *,
        duration_s: float,
        size: str = "320x180",
        rate: int = 10,
        source: str = "testsrc2",
        video_filter: str | None = None,
        output_args: Sequence[str] = (),
    ) -> Path: ...


class FramePts(Protocol):
    def __call__(self, source: Path) -> tuple[Fraction, list[int]]: ...


@pytest.fixture(scope="session")
def run_ffmpeg() -> RunFFmpeg:
    def run(*args: str) -> None:
        completed = subprocess.run(
            ["ffmpeg", "-hide_banner", "-nostdin", "-y", "-loglevel", "error", *args],
            check=False,
            capture_output=True,
            timeout=_TOOL_TIMEOUT_S,
        )

        if completed.returncode != 0:
            raise RuntimeError(f"ffmpeg failed: {completed.stderr.decode(errors='replace')}")

    return run


@pytest.fixture
def make_video(tmp_path: Path, run_ffmpeg: RunFFmpeg) -> MakeVideo:
    """H.264 клип в ``tmp_path`` из lavfi-источника (``testsrc2`` или, например, ``color=c=gray``)."""

    def make(
        name: str,
        *,
        duration_s: float,
        size: str = "320x180",
        rate: int = 10,
        source: str = "testsrc2",
        video_filter: str | None = None,
        output_args: Sequence[str] = (),
    ) -> Path:
        target = tmp_path / name
        filters = ("-vf", video_filter) if video_filter else ()
        separator = ":" if "=" in source else "="

        run_ffmpeg(
            "-f",
            "lavfi",
            "-i",
            f"{source}{separator}size={size}:rate={rate}:duration={duration_s}",
            *filters,
            "-c:v",
            "libx264",
            "-preset",
            "ultrafast",
            "-pix_fmt",
            "yuv420p",
            *output_args,
            str(target),
        )

        return target

    return make


@pytest.fixture(scope="session")
def frame_pts() -> FramePts:
    """Эталонные PTS кадров первого видеопотока по данным ffprobe (независимо от PyAV)."""

    def read(source: Path) -> tuple[Fraction, list[int]]:
        completed = subprocess.run(
            [
                "ffprobe",
                "-v",
                "error",
                "-select_streams",
                "v:0",
                "-show_entries",
                "stream=time_base:frame=pts",
                "-of",
                "json",
                str(source),
            ],
            check=True,
            capture_output=True,
            timeout=_TOOL_TIMEOUT_S,
        )
        payload = json.loads(completed.stdout)

        return Fraction(payload["streams"][0]["time_base"]), [int(frame["pts"]) for frame in payload["frames"]]

    return read


@pytest.fixture(scope="session")
def media_tools_config() -> MediaToolsConfig:
    return MediaToolsConfig(command_timeout=60.0)


@pytest.fixture(scope="session")
def prober(media_tools_config: MediaToolsConfig) -> FFprobeVideoProber:
    return FFprobeVideoProber(media_tools_config)


@pytest.fixture(scope="session")
def decoder() -> PyAvVideoDecoder:
    return PyAvVideoDecoder(PyAvConfig())
