from typing import Literal

from dataclasses import dataclass
from enum import StrEnum
from uuid import UUID

from src.application.inference import InferenceResultRef
from src.application.ingestion.dtos import FinalizedUpload, ScanTarget
from src.application.ocr.dtos import OcrTask
from src.application.transcription.dtos import (
    PreparedRecognition,
    RecognitionResultRef,
    RecognitionTask,
    TranscriptionSpec,
)
from src.application.transcription.routing import TranscriptionRoute
from src.application.vision.dtos import VisionTask
from src.domain.assets.security import SecurityReport
from src.domain.processing import JsonObject


@dataclass(frozen=True, slots=True)
class TaskOutcome:
    """Результат inference одного элемента батча (кадра / чанка / изображения)."""

    step: str
    ref: InferenceResultRef | None = None
    error_kind: Literal["retryable", "permanent"] | None = None
    error_code: str | None = None
    retry_after_seconds: float | None = None

    @property
    def succeeded(self) -> bool:
        return self.ref is not None


@dataclass(frozen=True, slots=True)
class ArtifactStageSpec:
    """Описание одного выходного файла в ``processing/{job_id}/result/{filename}``."""

    artifact_type: str
    filename: str
    content_type: str = "application/json"


@dataclass(frozen=True, slots=True)
class StageArtifactInput:
    job_id: UUID
    spec: ArtifactStageSpec


@dataclass(frozen=True, slots=True)
class StagedArtifact:
    artifact_type: str
    asset_id: UUID


@dataclass(frozen=True, slots=True)
class CompleteProcessingInput:
    job_id: UUID
    result: JsonObject
    artifacts: tuple[StagedArtifact, ...]


@dataclass(frozen=True, slots=True)
class FinalizeInferenceInput:
    job_id: UUID
    result_ref: InferenceResultRef


@dataclass(frozen=True, slots=True)
class TranscriptionPlan:
    job_id: UUID
    source_key: str
    source_version_id: str | None
    spec: TranscriptionSpec
    route: TranscriptionRoute
    output_key: str
    step_prefix: str = "transcribe"
    namespace: str = "audio"
    offset_ms: int = 0
    recognition_concurrency: int = 8


@dataclass(frozen=True, slots=True)
class PrepareAudioChunksInput:
    job_id: UUID
    source_key: str
    source_version_id: str | None
    route: TranscriptionRoute
    namespace: str = "audio"


@dataclass(frozen=True, slots=True)
class CollectSpeechTaskInput:
    call_id: UUID
    task: RecognitionTask


@dataclass(frozen=True, slots=True)
class AssembleTranscriptInput:
    job_id: UUID
    prepared: PreparedRecognition
    results: tuple[RecognitionResultRef, ...]
    spec: TranscriptionSpec
    output_key: str
    offset_ms: int = 0


@dataclass(frozen=True, slots=True)
class VideoExecutionPlan:
    ocr_provider: str | None
    ocr_tasks: tuple[OcrTask, ...]
    vision_tasks: tuple[VisionTask, ...]
    audio_plan: TranscriptionPlan | None
    best_effort: bool


@dataclass(frozen=True, slots=True)
class VideoAudioOutcome:
    transcript_ready: bool = False
    failed_count: int = 0


@dataclass(frozen=True, slots=True)
class AssembleVideoInput:
    job_id: UUID
    ocr_outcomes: dict[str, TaskOutcome]
    vision_outcomes: dict[str, TaskOutcome]
    audio_outcome: VideoAudioOutcome


@dataclass(frozen=True, slots=True)
class FinalizedJobOutput:
    summary: JsonObject
    artifacts: tuple[ArtifactStageSpec, ...]


@dataclass(frozen=True, slots=True)
class IngestionInput:
    upload_id: UUID


@dataclass(frozen=True, slots=True)
class FinalizationResult:
    upload: FinalizedUpload | None = None


@dataclass(frozen=True, slots=True)
class AcceptanceResult:
    target: ScanTarget | None = None


@dataclass(frozen=True, slots=True)
class ScanOutcome:
    report: SecurityReport | None = None


@dataclass(frozen=True, slots=True)
class ApplySecurityReportInput:
    asset_id: UUID
    report: SecurityReport


class IngestionStage(StrEnum):
    FINALIZATION = "finalization"
    ACCEPTANCE = "acceptance"
    SECURITY_SCAN = "security_scan"
    PUBLICATION = "publication"


@dataclass(frozen=True, slots=True)
class IngestionFailure:
    upload_id: UUID
    stage: IngestionStage
    error_type: str


@dataclass(frozen=True, slots=True)
class ExpirationInput:
    batch_size: int = 100
    max_batches: int = 20
