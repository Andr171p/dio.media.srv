from datetime import UTC, datetime
from uuid import UUID

from ddf.application.utils import get_or_raise_not_found
from ddf.domain.exceptions import InvalidStateError

from src.application.assets import AssetRepository
from src.application.uploads import UploadSessionRepository
from src.application.uploads.keys import build_staging_key
from src.domain.assets import Asset, AssetStatus
from src.domain.uploads import UploadStatus

from .config import DeletionConfig
from .dtos import DeletionPlan


async def prepare_deletion(
    asset_id: UUID,
    *,
    config: DeletionConfig,
    asset_repository: AssetRepository,
    upload_repository: UploadSessionRepository,
) -> DeletionPlan:
    asset = await get_or_raise_not_found(asset_repository.read, asset_id, Asset)

    now = datetime.now(UTC)

    if asset.status is AssetStatus.DELETED:
        return DeletionPlan(asset_id=asset.id, cleanup_not_before=now, already_deleted=True)

    if asset.status is not AssetStatus.DELETING:
        raise InvalidStateError("Asset is not awaiting deletion.")

    if (upload := await upload_repository.read_by_asset_id(asset.id)) is None:
        raise InvalidStateError("Asset has no associated upload session.")

    if upload.scope != asset.scope:
        raise InvalidStateError("Upload and asset scopes do not match.")

    if upload.status not in {
        UploadStatus.COMPLETED,
        UploadStatus.ABORTED,
        UploadStatus.EXPIRED,
        UploadStatus.FAILED,
    }:
        raise InvalidStateError("Asset has an active upload session.")

    storage_keys: list[str] = []

    if upload.target is not None:
        if upload.target.blob.storage_id != "primary":
            raise InvalidStateError("Unsupported storage backend.")

        storage_keys.append(upload.target.blob.key)

    else:
        # Multipart initialization могла завершиться в S3 до сохранения UploadTarget в БД.
        storage_keys.append(build_staging_key(upload.scope, upload.id))

    if asset.blob is not None:
        if asset.blob.storage_id != "primary":
            raise InvalidStateError("Unsupported storage backend.")

        storage_keys.append(asset.blob.key)

    return DeletionPlan(
        asset_id=asset.id,
        storage_keys=tuple(dict.fromkeys(storage_keys)),
        cleanup_not_before=max(now, upload.expires_at + config.cleanup_grace_period),
    )


__all__ = ["prepare_deletion"]
