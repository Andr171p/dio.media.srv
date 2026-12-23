from typing import Protocol

from dataclasses import dataclass
from pathlib import Path

from .dtos import AudioInfo

SYNCHRONIZED_SAMPLE_RATE = 16_000
SYNCHRONIZED_CHANNELS = 1


@dataclass(frozen=True, slots=True)
class AudioSlice:
    """Диапазон общей временной шкалы исходной медиа-записи."""

    stream_index: int
    origin_us: int

    start_ms: int
    end_ms: int

    def __post_init__(self) -> None:
        if self.stream_index < 0:
            raise ValueError("Invalid stream index")

        if not 0 <= self.start_ms < self.end_ms:
            raise ValueError("Invalid audio range")

    @property
    def duration_ms(self) -> int:
        return self.end_ms - self.start_ms

    @property
    def absolute_start_us(self) -> int:
        return self.origin_us + self.start_ms * 1000

    @property
    def sample_count(self) -> int:
        return self.duration_ms * (SYNCHRONIZED_SAMPLE_RATE // 1000)


class SynchronizedAudioExtractor(Protocol):
    async def extract_synchronized(
        self,
        source: Path,
        target: Path,
        *,
        audio_slice: AudioSlice,
        max_output_bytes: int,
    ) -> AudioInfo: ...
