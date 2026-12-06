from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class AudioChunk:
    """
    Запланированный диапазон исходной аудиозаписи.

    Все временные метки абсолютные, относительно начала подготовленной записи.
    Интервалы полуоткрытые.
    """

    index: int

    start_ms: int
    end_ms: int

    accepted_start_ms: int
    accepted_end_ms: int

    def __post_init__(self) -> None:
        if self.index < 0:
            raise ValueError("Invalid chunk index")

        if not (0 <= self.start_ms <= self.accepted_start_ms < self.accepted_end_ms <= self.end_ms):
            raise ValueError("Invalid chunk boundaries")

    @property
    def duration_ms(self) -> int:
        return self.end_ms - self.start_ms

    @property
    def accepted_duration_ms(self) -> int:
        return self.accepted_end_ms - self.accepted_start_ms


@dataclass(frozen=True, slots=True)
class AudioInfo:
    """Технические характеристики аудио-потока."""

    duration_ms: int
    sample_rate: int
    channels: int

    codec: str | None = None
    bit_rate: int | None = None


@dataclass(frozen=True, slots=True)
class PreparedAudio:
    """Результат подготовки аудио для распределённой обработки."""

    info: AudioInfo
    storage_prefix: str
    chunks: tuple[AudioChunk, ...]

    def chunk_key(self, index: int) -> str:
        return f"{self.storage_prefix}chunks/{index:06d}.flac"


@dataclass(frozen=True, slots=True)
class SpeechInterval:
    """Интервал речевой активности."""

    start_ms: int
    end_ms: int

    def __post_init__(self) -> None:
        if not 0 <= self.start_ms < self.end_ms:
            raise ValueError("Invalid speech interval")

    @property
    def duration_ms(self) -> int:
        return self.end_ms - self.start_ms
