from typing import Annotated, Literal

from dataclasses import dataclass
from uuid import UUID

from pydantic import BaseModel, Field, NonNegativeInt

from src.application.audio import AudioChunk
from src.application.inference import InferenceTarget, StoredInferenceResponse
from src.application.processing.dtos import ProcessingResult, ProcessingSpec

from .types import RecognitionMode, TranscriptionProfile

type SpeakerScope = Literal["recording", "chunk"]

Confidence = Annotated[
    float,
    Field(
        ge=0,
        le=1,
        allow_inf_nan=False,
        description="Нормализованная уверенность распознавания",
    ),
]


class TranscriptionSpec(ProcessingSpec):
    profile: TranscriptionProfile = Field(
        default=TranscriptionProfile.ACCURATE,
        description="Предпочтительный профиль обработки",
    )
    language: str | None = Field(
        default=None,
        description="Язык речи. None - автоматическое определение",
        examples=["ru", "en"],
    )
    diarization: bool = Field(default=False, description="Определять говорящих")
    word_timestamps: bool = Field(default=False, description="Возвращать временные метки отдельных слов")


class TranscriptionResult(ProcessingResult):
    language: str | None = None
    duration_ms: NonNegativeInt
    segments_count: NonNegativeInt
    speakers_count: NonNegativeInt | None = None
    speaker_scope: SpeakerScope | None = None


class TranscriptWord(BaseModel):
    text: str = Field(min_length=1, description="Распознанное слово")
    started_ms: NonNegativeInt = Field(description="Начало слова относительно начала записи")
    ended_ms: NonNegativeInt = Field(description="Конец слова относительно начала записи")
    confidence: Confidence | None = None


class TranscriptSegment(BaseModel):
    """Распознанный аудио сегмент."""

    id: str
    speaker: str | None = Field(description="Метка говорящего, если доступна")
    text: str = Field(min_length=1, description="Распознанный текст")
    started_ms: NonNegativeInt | None = Field(
        default=None,
        description="Начало фрагмента в миллисекундах от начала записи",
    )
    ended_ms: NonNegativeInt | None = Field(
        default=None,
        description="Конец фрагмента в миллисекундах от начала записи",
    )
    confidence: Confidence | None = None
    words: tuple[TranscriptWord, ...] | None = Field(default=None, description="Временные метки отдельных слов")


class ChunkSpeakerOverlap(BaseModel):
    """Статистика пересечения локальных спикеров в общей overlap-зоне соседних чанков."""

    left_chunk_index: NonNegativeInt
    right_chunk_index: NonNegativeInt

    zone_start_ms: NonNegativeInt
    zone_end_ms: NonNegativeInt

    left_speaker: str
    right_speaker: str

    overlap_ms: NonNegativeInt

    left_zone_ms: NonNegativeInt
    right_zone_ms: NonNegativeInt

    matched_words: NonNegativeInt


class Transcript(BaseModel):
    language: str | None = None
    duration_ms: NonNegativeInt
    segments: tuple[TranscriptSegment, ...]
    speaker_scope: SpeakerScope | None = None
    speaker_overlaps: tuple[ChunkSpeakerOverlap, ...] = ()

    @property
    def segments_count(self) -> int:
        return len(self.segments)

    @property
    def speakers_count(self) -> int | None:
        if self.speaker_scope == "chunk":
            return None

        speakers = {segment.speaker for segment in self.segments if segment.speaker is not None}
        return len(speakers) if speakers else None


class StoredRecognitionResponse(StoredInferenceResponse[Transcript]):
    """Нормализованный JSON для хранения результата распознавания в S3."""

    result: Transcript = Field(alias="transcript")

    @property
    def transcript(self) -> Transcript:
        """Для совместимости со старым контрактом."""
        return self.result


@dataclass(frozen=True, slots=True)
class RecognitionTarget:
    """Подготовленный объект для распознавания."""

    object_key: str
    chunk: AudioChunk

    @property
    def duration_ms(self) -> int:
        return self.chunk.end_ms - self.chunk.start_ms


@dataclass(frozen=True, slots=True)
class RecognitionResultRef:
    """Ссылка на сохранённый результат одного ASR-вызова."""

    chunk_index: int
    call_id: UUID
    object_key: str


@dataclass(frozen=True, slots=True)
class PreparedRecognition:
    """Объединяет подготовленные чанки одной записи."""

    mode: RecognitionMode
    duration_ms: int
    targets: tuple[RecognitionTarget, ...]


@dataclass(frozen=True, slots=True)
class RecognitionTask:
    """Входные данные для переиспользуемой операции распознавания аудио."""

    target: InferenceTarget
    chunk_target: RecognitionTarget
    spec: TranscriptionSpec
    max_source_bytes: int | None = None

    def __post_init__(self) -> None:
        if self.target.source_key != self.chunk_target.object_key:
            raise ValueError("ASR InferenceTarget source_key does not match RecognitionTarget object_key")
