from datetime import UTC, datetime
from uuid import UUID

from ddf.application.outbox import OutboxStore, save_events_to_outbox
from ddf.application.storage import MultipartStorage, ObjectStorage
from ddf.application.uow import UnitOfWork
from ddf.application.utils import get_or_raise_not_found
from ddf.domain.exceptions import InvalidStateError

from src.application.assets.repositories import AssetRepository
from src.domain.assets.models import Asset
from src.domain.assets.vo import BlobRef, FileMeta
from src.domain.uploads.models import UploadSession
from src.domain.uploads.types import UploadMode, UploadStatus

from .exceptions import UploadAcceptanceConflictError, UploadSizeMismatchError


async def accept_upload(
    upload: UploadSession,
    blob: BlobRef,
    meta: FileMeta,
    *,
    asset_repository: AssetRepository,
    outbox: OutboxStore,
    uow: UnitOfWork,
) -> UUID:
    asset = await get_or_raise_not_found(asset_repository.read, upload.asset_id, Asset)

    if upload.scope != asset.scope:
        raise InvalidStateError("Upload and asset scopes do not match.")

    if upload.status is UploadStatus.COMPLETED:
        if asset.blob != blob or asset.meta != meta:
            raise UploadAcceptanceConflictError()

        return asset.id

    if meta.size_bytes != upload.spec.size_bytes:
        raise UploadSizeMismatchError(expected=upload.spec.size_bytes, actual=meta.size_bytes)

    now = datetime.now(UTC)

    upload.complete(now=now)
    asset.mark_uploaded(meta=meta, blob=blob)

    await save_events_to_outbox(outbox, upload, asset)

    await uow.commit()

    return asset.id


async def finalize_upload(
    upload: UploadSession,
    *,
    storage: ObjectStorage,
    multipart_storage: MultipartStorage,
) -> BlobRef:
    """Подтверждает, что клиент действительно передал файл,
    для multipart ещё и завершает физическую загрузку.
    """

    if upload.status is not UploadStatus.FINALIZING:
        raise InvalidStateError("Upload is not finalizing.")

    if upload.target is None:
        raise InvalidStateError("Upload has no target.")

    target = upload.target

    if upload.mode is UploadMode.MULTIPART:
        ...

    meta = await storage.get_metadata(target.blob.key)

    if meta.size != upload.spec.size_bytes:
        raise UploadSizeMismatchError(expected=upload.spec.size_bytes, actual=meta.size)

    return BlobRef(storage_id=target.blob.storage_id, key=target.blob.key, version_id=meta.version_id)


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
