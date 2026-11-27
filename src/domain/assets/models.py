"""
Основные инварианты ``Asset``:

 - ``READY`` требует metadata и blob (нельзя опубликовать отсутствующий объект);
 - ``READY`` требует прохождения обязательных проверок (security by design);
 - содержимое опубликованного Asset неизменяемо;
 - ``AssetScope`` нельзя произвольно менять (изоляция организаций и продуктов).
"""

from dataclasses import dataclass
from datetime import datetime
from uuid import UUID

from ddf.domain.exceptions import InvalidStateError
from ddf.domain.models import AggregateRoot

from src.domain.assets.types import AssetStatus
from src.domain.assets.vo import AssetScope, BlobRef, FileMeta


@dataclass(kw_only=True)
class Asset(AggregateRoot):
    """Логический медиа-объект и его жизненный цикл."""

    scope: AssetScope
    status: AssetStatus
    created_by: UUID | None = None

    meta: FileMeta | None = None
    blob: BlobRef | None = None

    ready_at: datetime | None = None
    version: int = 0

    @property
    def is_ready(self) -> bool:
        return self.status is AssetStatus.READY and self.ready_at is not None

    def mark_uploaded(self, *, meta: FileMeta, blob: BlobRef) -> None:
        self._ensure_status(AssetStatus.PENDING)

        self.meta = meta
        self.blob = blob
        self.status = AssetStatus.QUARANTINED

    def mark_ready(self, *, now: datetime) -> None:
        self._ensure_status(AssetStatus.QUARANTINED)

        if self.meta is None or self.blob is None:
            raise InvalidStateError("Cannot mark asset as ready without file metadata and blob reference.")

        self.status = AssetStatus.READY
        self.ready_at = now

    def reject(self) -> None:
        self._ensure_status(AssetStatus.QUARANTINED)
        self.status = AssetStatus.REJECTED

    def _ensure_status(self, expected: AssetStatus) -> None:
        if self.status is not expected:
            raise InvalidStateError(
                f"Invalid asset status: expected '{expected.value}', got '{self.status.value}'.",
            )
