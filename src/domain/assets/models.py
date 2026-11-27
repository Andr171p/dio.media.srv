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

from .events import AssetDeletionRequested
from .types import AssetStatus
from .vo import AssetScope, BlobRef, FileMeta


@dataclass(kw_only=True)
class Asset(AggregateRoot):
    """Логический медиа-объект и его жизненный цикл."""

    scope: AssetScope
    status: AssetStatus
    created_by: UUID | None = None

    meta: FileMeta | None = None
    blob: BlobRef | None = None

    ready_at: datetime | None = None
    deletion_requested_at: datetime | None = None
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

    def request_deletion(self, *, now: datetime) -> bool:
        """Инициирует удаление медиа-объекта."""

        if self.status in {AssetStatus.DELETING, AssetStatus.DELETED}:
            return False

        if self.status not in {
            AssetStatus.PENDING,
            AssetStatus.QUARANTINED,
            AssetStatus.READY,
            AssetStatus.REJECTED,
            AssetStatus.FAILED,
        }:
            raise InvalidStateError(f"Cannot delete asset in status {self.status.value!r}.")

        self.status = AssetStatus.DELETING
        self.deletion_requested_at = now

        self.register_event(AssetDeletionRequested(asset_id=self.id, occurred_on=now))

        return True

    def mark_deleted(self, *, now: datetime) -> bool:
        """Подтверждает завершение физического удаления."""

        if self.status is AssetStatus.DELETED:
            return False

        self._ensure_status(AssetStatus.DELETING)

        self.status = AssetStatus.DELETED
        self.deleted_at = now

        return True

    def _ensure_status(self, expected: AssetStatus) -> None:
        if self.status is not expected:
            raise InvalidStateError(
                f"Invalid asset status: expected '{expected.value}', got '{self.status.value}'.",
            )
