from http import HTTPStatus
from uuid import UUID

from ddf.domain.exceptions import DomainError


class AssetNotReadyError(DomainError):
    """Медиа-объект ещё не готов к использованию (status != ``READY``)."""

    status_code = HTTPStatus.CONFLICT
    error_code = "asset_not_ready"

    def __init__(self, asset_id: UUID, *, status: str | None = None) -> None:
        self.asset_id = asset_id
        self.status = status
        if status is not None:
            message = f"Asset {asset_id!r} is not ready (current status: {status!r})."
        else:
            message = f"Asset {asset_id!r} is not ready."
        super().__init__(message)
