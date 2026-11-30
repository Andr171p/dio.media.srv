from datetime import UTC, datetime
from uuid import UUID

from ddf.application.outbox import OutboxStore, save_events_to_outbox
from ddf.application.uow import UnitOfWork
from ddf.application.utils import get_or_raise_not_found
from ddf.domain.exceptions import InvalidStateError

from src.application.assets import AssetRepository
from src.application.uploads import UploadSessionRepository
from src.domain.assets import Asset, AssetStatus, BlobRef, FileMeta
from src.domain.uploads import UploadSession, UploadStatus
from src.domain.uploads.exceptions import InvalidUploadStateError

from .dtos import ScanTarget
from .exceptions import UploadAcceptanceConflictError, UploadSizeMismatchError


async def accept_upload(
    upload_id: UUID,
    blob: BlobRef,
    meta: FileMeta,
    *,
    upload_repository: UploadSessionRepository,
    asset_repository: AssetRepository,
    outbox: OutboxStore,
    uow: UnitOfWork,
) -> ScanTarget | None:
    upload = await get_or_raise_not_found(upload_repository.read, upload_id, UploadSession)
    asset = await get_or_raise_not_found(asset_repository.read, upload.asset_id, Asset)

    if upload.scope != asset.scope:
        raise InvalidStateError("Upload and asset scopes do not match.")

    if upload.status is UploadStatus.COMPLETED:
        if asset.status is not AssetStatus.QUARANTINED:
            return None

        if asset.blob != blob or asset.meta != meta:
            raise UploadAcceptanceConflictError()

        return ScanTarget(asset_id=asset.id, blob=blob, size_bytes=meta.size_bytes)

    if upload.status is not UploadStatus.FINALIZING:
        raise InvalidUploadStateError()

    if asset.status is not AssetStatus.PENDING:
        raise InvalidStateError("Asset cannot accept uploaded content.")

    if meta.size_bytes != upload.spec.size_bytes:
        raise UploadSizeMismatchError(expected=upload.spec.size_bytes, actual=meta.size_bytes)

    now = datetime.now(UTC)

    upload.complete(now=now)
    asset.mark_uploaded(meta=meta, blob=blob)

    await upload_repository.update(upload)
    await asset_repository.update(asset)

    await save_events_to_outbox(outbox, upload, asset)

    await uow.commit()

    return ScanTarget(asset_id=asset.id, blob=blob, size_bytes=meta.size_bytes)


async def complete_deletion(
    asset_id: UUID,
    *,
    asset_repository: AssetRepository,
    outbox: OutboxStore,
    uow: UnitOfWork,
) -> None:
    asset = await get_or_raise_not_found(asset_repository.read, asset_id, Asset)

    if asset.mark_deleted(now=datetime.now(UTC)):
        await asset_repository.update(asset)
        await save_events_to_outbox(outbox, asset)
        await uow.commit()
