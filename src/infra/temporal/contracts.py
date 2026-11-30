from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum
from uuid import UUID

from src.application.ingestion.dtos import FinalizedUpload, ScanTarget
from src.domain.assets.security import SecurityReport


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


@dataclass(frozen=True, slots=True, kw_only=True)
class DeletionInput:
    asset_id: UUID


@dataclass(frozen=True, slots=True, kw_only=True)
class DeletionPlan:
    asset_id: UUID
    cleanup_not_before: datetime
    already_deleted: bool = False
