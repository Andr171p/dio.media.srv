"""Модульная абстракция ``VideoProber`` получает сведения о контейнере и дорожках
в структурированном виде без полного декодирования видео.

Может переиспользоваться для:
- анализа видео;
- извлечения аудиодорожек;
- генерации превью;
- технической валидации загруженных видеозаписей;
- будущего транскодирования;
- обогащения метаданных ``Asset``.
"""

from typing import Protocol

from dataclasses import dataclass
from fractions import Fraction
from pathlib import Path


@dataclass(frozen=True, slots=True)
class VideoStream:
    index: int
    codec: str

    width: int
    height: int
    average_fps: Fraction | None

    start_us: int | None
    duration_us: int | None

    is_default: bool


@dataclass(frozen=True, slots=True)
class AudioStream:
    index: int
    codec: str

    sample_rate: int
    channels: int

    start_us: int | None
    duration_us: int | None

    is_default: bool


@dataclass(frozen=True, slots=True)
class VideoInfo:
    formats: tuple[str, ...]

    origin_us: int
    duration_ms: int

    video_streams: tuple[VideoStream, ...]
    audio_streams: tuple[AudioStream, ...]


class VideoProber(Protocol):
    async def probe(self, source: Path) -> VideoInfo: ...
