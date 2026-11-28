from datetime import UTC, datetime

from ddf.application.uow import UnitOfWork
from ddf.domain.exceptions import InvalidStateError

from src.application.assets.repositories import AssetRepository
from src.application.uploads.repositories import UploadSessionRepository
from src.domain.assets.models import Asset
from src.domain.assets.vo import BlobRef, FileMeta
from src.domain.uploads.models import UploadSession
from src.domain.uploads.types import UploadStatus


async def accept_upload(
    upload: UploadSession,
    asset: Asset,
    *,
    blob: BlobRef,
    meta: FileMeta,
    upload_repository: UploadSessionRepository,
    asset_repository: AssetRepository,
    uow: UnitOfWork,
) -> None:
    if upload.asset_id != asset.id or upload.scope != asset.scope:
        raise InvalidStateError("Upload does not belong to the asset.")

    if upload.status is UploadStatus.COMPLETED:
        if asset.blob != blob or asset.meta != meta:
            raise InvalidStateError("Accepted upload content has changed.")

        return

    asset.mark_uploaded(blob=blob, meta=meta)
    upload.complete(now=datetime.now(UTC))

    await asset_repository.update(asset)
    await upload_repository.update(upload)

    await uow.commit()
