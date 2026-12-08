from http import HTTPStatus
from uuid import UUID

from ddf.application.exceptions import ApplicationError


class AssetUploadInProgressError(ApplicationError):
    """Удаление невозможно, пока загрузка медиа-объекта ещё не завершена."""

    status_code = HTTPStatus.CONFLICT
    error_code = "asset_upload_in_progress"

    def __init__(self, asset_id: UUID) -> None:
        self.asset_id = asset_id
        message = f"Cannot delete asset {asset_id!r} while upload is still in progress."
        super().__init__(message)


class GeneratedAssetConflictError(ApplicationError):
    status_code = HTTPStatus.CONFLICT
    error_code = "generated_asset_conflict"

    def __init__(self, asset_id: UUID) -> None:
        self.asset_id = asset_id
        message = ""
        super().__init__(message)


class GeneratedAssetUnavailableError(ApplicationError):
    status_code = ...
    error_code = "generated_asset_unavailable"
