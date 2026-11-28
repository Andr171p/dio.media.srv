from dataclasses import dataclass
from uuid import UUID

from src.domain.assets.vo import BlobRef


@dataclass(frozen=True, slots=True, kw_only=True)
class IngestionInput:
    upload_id: UUID


@dataclass(frozen=True, slots=True, kw_only=True)
class FinalizedUpload:
    upload_id: UUID
    blob: BlobRef


@dataclass(frozen=True, slots=True, kw_only=True)
class SealedUpload:
    upload_id: UUID
    blob: BlobRef


@dataclass(frozen=True, slots=True, kw_only=True)
class InspectedUpload:
    upload_id: UUID
    blob: BlobRef

    size_bytes: int
    content_type: str
    checksum: str | None = None
