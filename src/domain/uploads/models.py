from dataclasses import dataclass
from datetime import datetime
from uuid import UUID

from ddf.domain.exceptions import InvalidStateError
from ddf.domain.models import AggregateRoot

from src.domain.assets.vo import AssetScope

from .events import UploadCompletionRequested, UploadExpired
from .exceptions import (
    InvalidUploadPartsError,
    InvalidUploadStateError,
    UnexpectedUploadPartsError,
    UploadCompletionConflictError,
    UploadExpiredError,
)
from .types import CompletionPart, UploadMode, UploadStatus
from .vo import UploadSpec, UploadTarget


@dataclass(kw_only=True)
class UploadSession(AggregateRoot):
    """Временный процесс передачи файла в хранилище."""

    asset_id: UUID

    scope: AssetScope
    spec: UploadSpec

    mode: UploadMode
    status: UploadStatus

    expires_at: datetime

    part_size_bytes: int | None = None
    completion_parts: tuple[CompletionPart, ...] | None = None

    target: UploadTarget | None = None
    completed_at: datetime | None = None

    version: int = 0

    @property
    def part_count(self) -> int:
        if self.part_size_bytes is None:
            raise InvalidStateError("Upload session has no multipart plan.")

        return (self.spec.size_bytes + self.part_size_bytes - 1) // self.part_size_bytes

    def ensure_open(self, *, now: datetime) -> UploadTarget:
        self._ensure_status(UploadStatus.OPEN)
        self._ensure_not_expired(now)

        if self.target is None:
            raise InvalidStateError("Open upload session has no target.")

        return self.target

    def open(self, *, target: UploadTarget, now: datetime) -> None:
        self._ensure_status(UploadStatus.INITIALIZING)
        self._ensure_not_expired(now)

        if self.mode is UploadMode.MULTIPART:
            if not target.provider_upload_id:
                raise InvalidStateError("Multipart upload requires provider upload ID.")

            if self.part_size_bytes is None or self.part_size_bytes <= 0 or self.spec.size_bytes <= 0:
                raise InvalidStateError("Multipart upload requires a valid plan.")

        elif target.provider_upload_id is not None:
            raise InvalidStateError("Single upload cannot have provider upload ID.")

        self.target = target
        self.status = UploadStatus.OPEN

    def request_completion(self, *, parts: tuple[CompletionPart, ...] = (), now: datetime) -> bool:
        """Возвращает ``True``, если принято новое намерение."""

        parts = tuple(sorted(parts))

        if self.status in {UploadStatus.FINALIZING, UploadStatus.COMPLETED}:
            if self.completion_parts != parts:
                raise UploadCompletionConflictError(
                    f"Upload session {self.id!r} already has different completion parts.",
                )

            return False

        self.ensure_open(now=now)
        _validate_completion_parts(self, parts)

        self.completion_parts = parts
        self.status = UploadStatus.FINALIZING

        self.register_event(UploadCompletionRequested(upload_id=self.id, occurred_on=now))

        return True

    def complete(self, *, now: datetime) -> None:
        self._ensure_status(UploadStatus.FINALIZING)

        if self.completion_parts is None:
            raise InvalidStateError("Upload session has no completion intent.")

        self.status = UploadStatus.COMPLETED
        self.completed_at = now

    def abort(self) -> None:
        if self.status not in {UploadStatus.INITIALIZING, UploadStatus.OPEN}:
            raise InvalidStateError("Upload session cannot be aborted.")

        self.status = UploadStatus.ABORTED

    def is_expired(self, *, now: datetime) -> bool:
        """Возвращает ``True``, если сессия загрузки истекла к моменту ``now``."""
        return now >= self.expires_at

    def expire(self, *, now: datetime) -> bool:
        if self.status is UploadStatus.EXPIRED:
            return False

        if self.status not in {UploadStatus.INITIALIZING, UploadStatus.OPEN}:
            raise InvalidUploadStateError()

        if not self.is_expired(now=now):
            raise InvalidUploadStateError("Upload session has not expired.")

        self.status = UploadStatus.EXPIRED

        self.register_event(UploadExpired(upload_id=self.id, asset_id=self.asset_id, occurred_on=now))

        return True

    def fail(self) -> None:
        if self.status not in {UploadStatus.INITIALIZING, UploadStatus.FINALIZING}:
            raise InvalidStateError("Upload session cannot be marked as failed.")

        self.status = UploadStatus.FAILED

    def _ensure_status(self, expected: UploadStatus) -> None:
        if self.status is not expected:
            raise InvalidStateError(
                f"Invalid upload session status: expected '{expected.value}', got '{self.status.value}'.",
            )

    def _ensure_not_expired(self, now: datetime) -> None:
        if now >= self.expires_at:
            raise UploadExpiredError(f"Upload session expired at {self.expires_at.isoformat()}.")


def _validate_completion_parts(upload: UploadSession, parts: tuple[CompletionPart, ...]) -> None:
    if upload.mode is UploadMode.SINGLE:
        if parts:
            raise UnexpectedUploadPartsError()

        return

    if len(parts) != upload.part_count:
        raise InvalidUploadPartsError()

    if any(number != expected or not etag.strip() for expected, (number, etag) in enumerate(parts, start=1)):
        raise InvalidUploadPartsError()
