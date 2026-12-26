"""
Основные инварианты ``Asset``:

 - ``READY`` требует metadata и blob (нельзя опубликовать отсутствующий объект);
 - ``READY`` требует прохождения обязательных проверок (security by design);
 - содержимое опубликованного Asset неизменяемо;
 - ``AssetScope`` нельзя произвольно менять (изоляция организаций и продуктов);
 - ``GENERATED`` требует ``generated_by_job_id``; ``UPLOADED`` не может его иметь.
"""

from dataclasses import dataclass
from datetime import datetime
from uuid import UUID

from ddf.domain.exceptions import InvalidStateError
from ddf.domain.models import AggregateRoot

from .events import AssetDeleted, AssetDeletionRequested, AssetReady, AssetRejected
from .security import SecurityReport, SecurityVerdict
from .types import AssetFailureReason, AssetOrigin, AssetStatus
from .vo import AssetScope, BlobRef, FileMeta


@dataclass(kw_only=True)
class Asset(AggregateRoot):
    """Логический медиа-объект и его жизненный цикл."""

    scope: AssetScope
    status: AssetStatus
    origin: AssetOrigin = AssetOrigin.UPLOADED

    created_by: UUID | None = None
    generated_by_job_id: UUID | None = None

    meta: FileMeta | None = None
    blob: BlobRef | None = None

    ready_at: datetime | None = None
    deletion_requested_at: datetime | None = None
    version: int = 0

    security_report: SecurityReport | None = None
    failure_reason: AssetFailureReason | None = None

    @property
    def is_ready(self) -> bool:
        return self.status is AssetStatus.READY and self.ready_at is not None

    def mark_uploaded(self, *, meta: FileMeta, blob: BlobRef) -> None:
        self._ensure_status(AssetStatus.PENDING)

        self.meta = meta
        self.blob = blob
        self.status = AssetStatus.QUARANTINED

    def mark_ready(self, *, now: datetime, report: SecurityReport) -> None:
        self._ensure_status(AssetStatus.QUARANTINED)

        if self.meta is None or self.blob is None:
            raise InvalidStateError("Cannot mark asset as ready without file metadata and blob reference.")

        if report.blob != self.blob:
            raise InvalidStateError("Security report belongs to another blob.")

        if report.verdict is not SecurityVerdict.CLEAN:
            raise InvalidStateError("Cannot publish an asset that failed security checks.")

        self.security_report = report
        self.status = AssetStatus.READY
        self.ready_at = now
        self.failure_reason = None

        self.register_event(
            AssetReady(
                asset_id=self.id,
                namespace=self.scope.namespace,
                origin=self.origin.value,
                occurred_on=now,
            )
        )

    def reject(self, *, now: datetime, report: SecurityReport) -> None:
        self._ensure_status(AssetStatus.QUARANTINED)

        if report.blob != self.blob:
            raise InvalidStateError(
                "Security report belongs to another blob.",
            )

        # noinspection PyUnreachableCode
        match report.verdict:
            case SecurityVerdict.INFECTED:
                reason = AssetFailureReason.MALWARE_DETECTED

            case SecurityVerdict.UNSCANNABLE:
                reason = AssetFailureReason.CONTENT_NOT_SCANNABLE

            case _:
                raise InvalidStateError("Cannot reject an asset with a clean verdict.")

        self.security_report = report
        self.failure_reason = reason
        self.status = AssetStatus.REJECTED

        self.register_event(
            AssetRejected(
                asset_id=self.id,
                namespace=self.scope.namespace,
                origin=self.origin.value,
                occurred_on=now,
            )
        )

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

        self.register_event(
            AssetDeleted(
                asset_id=self.id,
                namespace=self.scope.namespace,
                origin=self.origin.value,
                occurred_on=now,
            )
        )

        return True

    def _ensure_status(self, expected: AssetStatus) -> None:
        if self.status is not expected:
            raise InvalidStateError(
                f"Invalid asset status: expected '{expected.value}', got '{self.status.value}'.",
            )
