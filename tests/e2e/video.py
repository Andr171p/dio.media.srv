"""Synthetic MP4 builders for e2e video analysis tests."""

from __future__ import annotations

import shutil
import subprocess
import tempfile
from collections.abc import Sequence
from pathlib import Path

FFMPEG_AVAILABLE = shutil.which("ffmpeg") is not None


def build_synthetic_mp4(
    *,
    scenes: Sequence[str] = ("red", "green", "blue"),
    scene_seconds: int = 2,
    size: str = "320x180",
    rate: int = 10,
    audio: bool = True,
) -> bytes:
    """H.264/AAC MP4 из сцен сплошного цвета: каждая смена цвета - гарантированный scene change.

    Keyframe каждую секунду, чтобы seek по ``time_range`` не зависел от длины GOP.
    """

    duration = len(scenes) * scene_seconds
    inputs: list[str] = []
    for color in scenes:
        inputs += ["-f", "lavfi", "-i", f"color=c={color}:s={size}:r={rate}:d={scene_seconds}"]
    if audio:
        inputs += ["-f", "lavfi", "-i", f"anullsrc=r=16000:cl=mono:d={duration}"]

    concat = "".join(f"[{index}:v]" for index in range(len(scenes))) + f"concat=n={len(scenes)}:v=1:a=0[v]"
    audio_args = ["-map", f"{len(scenes)}:a", "-c:a", "aac", "-b:a", "32k"] if audio else []

    with tempfile.TemporaryDirectory() as workspace:
        output = Path(workspace) / "synthetic.mp4"
        subprocess.run(
            [
                "ffmpeg",
                "-hide_banner",
                "-loglevel",
                "error",
                *inputs,
                "-filter_complex",
                concat,
                "-map",
                "[v]",
                "-c:v",
                "libx264",
                "-pix_fmt",
                "yuv420p",
                "-g",
                str(rate),
                *audio_args,
                "-t",
                str(duration),
                "-movflags",
                "+faststart",
                str(output),
            ],
            check=True,
            capture_output=True,
            timeout=60,
        )
        return output.read_bytes()


def cut_mp4_clip(source: Path, *, start_seconds: float, duration_seconds: float, height: int = 720) -> bytes:
    """Перекодированный фрагмент реального ролика: точные границы и малый размер для одиночного upload."""

    with tempfile.TemporaryDirectory() as workspace:
        output = Path(workspace) / "clip.mp4"
        subprocess.run(
            [
                "ffmpeg",
                "-hide_banner",
                "-loglevel",
                "error",
                "-ss",
                str(start_seconds),
                "-i",
                str(source),
                "-t",
                str(duration_seconds),
                "-vf",
                f"scale=-2:{height}",
                "-c:v",
                "libx264",
                "-pix_fmt",
                "yuv420p",
                "-c:a",
                "aac",
                "-b:a",
                "64k",
                "-movflags",
                "+faststart",
                str(output),
            ],
            check=True,
            capture_output=True,
            timeout=120,
        )
        return output.read_bytes()


__all__ = ["FFMPEG_AVAILABLE", "build_synthetic_mp4", "cut_mp4_clip"]
