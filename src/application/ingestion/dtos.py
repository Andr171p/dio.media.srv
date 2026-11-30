from dataclasses import dataclass
from uuid import UUID

from src.domain.assets import BlobRef


@dataclass(frozen=True, slots=True)
class FinalizedUpload:
    upload_id: UUID
    blob: BlobRef
    size_bytes: int


@dataclass(frozen=True, slots=True)
class ScanTarget:
    asset_id: UUID
    blob: BlobRef
    size_bytes: int
