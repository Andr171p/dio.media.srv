from dataclasses import dataclass

from src.domain.assets.vo import BlobRef, Checksum


@dataclass(frozen=True, slots=True)
class UploadTarget:
    """Сохраняемые технические сведения о месте загрузки."""

    blob: BlobRef
    provider_upload_id: str | None = None


@dataclass(frozen=True, slots=True)
class UploadSpec:
    """Характеристики, заявленные клиентом (нельзя доверять)."""

    filename: str
    size_bytes: int
    content_type: str | None = None
    checksum: Checksum | None = None
