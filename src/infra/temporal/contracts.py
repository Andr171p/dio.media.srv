from typing import Literal

from dataclasses import dataclass
from enum import StrEnum
from uuid import UUID

from src.application.inference import InferenceResultRef
from src.application.ingestion.dtos import FinalizedUpload, ScanTarget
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
class StagedArtifact:
    artifact_type: str
    asset_id: UUID


@dataclass(frozen=True, slots=True)
class CompleteProcessingInput:
    job_id: UUID
    result: JsonObject
    artifacts: tuple[StagedArtifact, ...]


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
