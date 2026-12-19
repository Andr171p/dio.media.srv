"""Контракты и инварианты данных."""

from typing import Annotated, Literal, Self

from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, NonNegativeInt, PositiveInt, model_validator

from src.application.ocr.dtos import OcrExecution, OcrResult, OcrSpec
from src.application.processing.dtos import ProcessingResult, ProcessingSpec
from src.application.transcription.dtos import TranscriptionSpec
from src.application.transcription.routing import TranscriptionRoute
from src.application.video.dtos import SamplingPolicy
from src.application.video.types import FrameSelectionReason
from src.application.vision.dtos import VisionExecution, VisionResult, VisionSpec

from .types import VideoAnalysisMode, VideoContentType, VideoFailurePolicy

Sha256 = Annotated[str, Field(pattern=r"^[a-f0-9]{64}$")]


class TimeRange(BaseModel):
    """Полуоткрытый временной диапазон - [start_ms: end_ms).

    Все выходные timestamps следует хранить относительно начала исходной записи,
    даже если обработан только её фрагмент.

    Можно использовать для повторного анализа фрагмента видео без полного прогона.
    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    start_ms: NonNegativeInt = 0
    end_ms: PositiveInt | None = None

    @model_validator(mode="after")
    def validate_range(self) -> Self:
        if self.end_ms is not None and self.end_ms <= self.start_ms:
            raise ValueError("End time must be greater than start time")

        return self


class VideoAnalysisSpec(ProcessingSpec):
    """Spec настройки выполнения операции видео анализа.

    Верхнеуровневый ``mode`` отвечает за стратегию обработки видео,
    а вложенные modes - за качество и стоимость конкретных моделей.

    Важно учесть: лимит ``max_visual_frames`` - это количество выбранных кадров,
    не является количеством платных запросов к модели.
    При включённых OCR и Vision каждый выбранный кадр потенциально приводит к двум inference calls.
    """

    mode: VideoAnalysisMode = VideoAnalysisMode.BALANCED
    content_type: VideoContentType = VideoContentType.GENERAL

    time_range: TimeRange | None = None

    video_stream_index: NonNegativeInt | None = None
    audio_stream_index: NonNegativeInt | None = None

    transcription: TranscriptionSpec | None = None
    ocr: OcrSpec | None = None
    vision: VisionSpec | None = Field(default_factory=VisionSpec)

    max_visual_frames: int | None = Field(default=None, ge=1, le=10_000)

    failure_policy: VideoFailurePolicy = VideoFailurePolicy.STRICT

    @model_validator(mode="after")
    def validate_operations(self) -> Self:
        if all(operation is None for operation in (self.transcription, self.ocr, self.vision)):
            raise ValueError("At least one analysis capability must be enabled")

        if self.audio_stream_index is not None and self.transcription is None:
            raise ValueError("Audio stream selection requires transcription")

        if (
            self.ocr is None
            and self.vision is None
            and (self.max_visual_frames is not None or self.video_stream_index is not None)
        ):
            raise ValueError("Visual parameters require OCR or Vision")

        return self


class VideoAnalysisExecution(BaseModel):
    """Метаданные выполнения видео анализа (зафиксированный план).

    Перед созданием ``ProcessingJob`` необходимо зафиксировать все параметры,
    влияющие на результат и бюджет обработки.
    После запуска обработки изменение конфигурации OCR или Vision
    не должно менять поведение оставшихся inference steps.
    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    sampling: SamplingPolicy

    sampling_version: str
    preparation_version: str

    coverage_window_ms: PositiveInt = 30_000

    transcription: TranscriptionRoute | None = None
    ocr: OcrExecution | None = None
    vision: VisionExecution | None = None


class PreparedFrame(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    index: NonNegativeInt

    timestamp_ms: NonNegativeInt

    object_key: str
    sha256: Sha256
    size_bytes: PositiveInt

    width: PositiveInt
    height: PositiveInt

    reason: FrameSelectionReason


class AnalysisGap(BaseModel):
    """Пробел в анализе - означает необработанный или недоступный диапазон,
    а не обычный интервал между двумя выбранными кадрами.
    Sampling по определению не обеспечивает непрерывного наблюдения.
    """

    start_ms: NonNegativeInt
    end_ms: PositiveInt
    capability: Literal["transcription", "ocr", "vision"]
    reason: str


class PreparedVideoManifest(BaseModel):
    """Manifest для надёжного исполнения анализа видео.

    Хранится внутри workspace выполняемой job, пример структуры:

    ```plain
    processing/{job_id}/
    ├── preparation/
    │   ├── manifest.json - манифест в формате JSON
    │   └── {generation_id}/
    │       ├── audio.flac
    │       └── frames/
    │           ├── 00000000.png
    │           ├── 00000001.png
    │           └── ...
    │
    ├── inference/
    │   ├── {call_id}/
    │   │   └── response.json
    │   └── ...
    │
    └── result/
        ├── timeline.jsonl
        ├── transcript.json
        └── manifest.json  - манифест в формате JSON
    ```

    ``generation_id`` позволяет избежать конфликтов между повторными или конкурентными preparation activities.
    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    schema_version: int = 1

    job_id: UUID
    generation_id: UUID

    source_asset_id: UUID
    source_key: str
    source_version_id: str | None

    fingerprint: str

    origin_us: int
    duration_ms: PositiveInt
    processed_range: TimeRange

    video_stream_index: NonNegativeInt | None = None
    audio_stream_index: NonNegativeInt | None = None

    audio_object_key: str | None = None
    audio_start_ms: NonNegativeInt | None = None
    audio_sha256: Sha256 | None = None
    audio_size_bytes: PositiveInt | None = None

    frames: tuple[PreparedFrame, ...]

    candidates_count: NonNegativeInt
    budget_blocked_candidates: NonNegativeInt = 0
    selection_budget_exhausted: bool = False

    sampling_version: str
    preparation_version: str

    gaps: tuple[AnalysisGap, ...] = Field(default_factory=tuple)


class VisualObservation(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    frame_index: NonNegativeInt
    timestamp_ms: NonNegativeInt
    reason: FrameSelectionReason
    frame_asset_id: UUID | None = None

    ocr: OcrResult | None = None
    vision: VisionResult | None = None


class VideoAnalysisResult(ProcessingResult):
    """Результат работы операции видео анализа.

    ``partial=True`` позволяет потребителю понять, что не все запланированные операции завершились успешно.

    Достижение заданного лимита кадров само по себе не должно считаться ошибкой:
    если план обеспечивает требуемую coverage в рамках согласованного бюджета,
    job может завершиться успешно. Ошибка возникает,
    когда обязательные требования к обработке выполнить не удалось.
    """

    duration_ms: PositiveInt
    processed_range: TimeRange

    candidates_count: NonNegativeInt
    selected_frames_count: NonNegativeInt
    ocr_completed_count: NonNegativeInt
    vision_completed_count: NonNegativeInt
    failed_inferences_count: NonNegativeInt

    transcript_asset_id: UUID | None = None
    timeline_asset_id: UUID | None = None

    partial: bool = False
    selection_budget_exhausted: bool = False
