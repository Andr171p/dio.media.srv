from dataclasses import dataclass
from datetime import datetime
from uuid import UUID

from ddf.domain.exceptions import InvalidStateError
from ddf.domain.models import AggregateRoot

from src.domain.assets.vo import AssetScope

from .exceptions import UploadExpiredError
from .types import UploadMode, UploadStatus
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

    target: UploadTarget | None = None
    completed_at: datetime | None = None

    version: int = 0

    def open(self, *, target: UploadTarget) -> None:
        self._ensure_status(UploadStatus.INITIALIZING)

        if self.mode is UploadMode.MULTIPART and target.provider_upload_id is None:
            raise InvalidStateError("Cannot open multipart upload session without target provider_upload_id.")

        self.target = target
        self.status = UploadStatus.OPEN

    def request_completion(self, *, now: datetime) -> None:
        self._ensure_status(UploadStatus.OPEN)

        if now >= self.expires_at:
            raise UploadExpiredError(
                f"Upload session expired at {self.expires_at.isoformat()} (current time: {now.isoformat()}).",
            )

        self.status = UploadStatus.FINALIZING

    def complete(self, *, now: datetime) -> None:
        self._ensure_status(UploadStatus.FINALIZING)

        self.status = UploadStatus.COMPLETED
        self.completed_at = now

    def _ensure_status(self, expected: UploadStatus) -> None:
        if self.status is not expected:
            raise InvalidStateError(
                f"Invalid upload session status: expected '{expected.value}', got '{self.status.value}'.",
            )
