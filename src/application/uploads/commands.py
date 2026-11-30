import logging
from datetime import UTC, datetime
from uuid import UUID

from ddf.application.exceptions import ConcurrentModificationError
from ddf.application.outbox import OutboxStore, save_events_to_outbox
from ddf.application.storage import MultipartStorage, ObjectStorage
from ddf.application.uow import UnitOfWork
from ddf.application.utils import get_or_raise_not_found
from ddf.domain.exceptions import InvalidStateError

from src.application.assets.access import ensure_scope_access
from src.application.assets.repositories import AssetRepository
from src.application.auth import Auth
from src.domain.assets.models import Asset
from src.domain.assets.types import AssetStatus
from src.domain.assets.vo import AssetScope, BlobRef
from src.domain.uploads import (
    UploadMode,
    UploadSession,
    UploadSpec,
    UploadStatus,
    UploadTarget,
    ensure_same_upload,
)
from src.domain.uploads.exceptions import InvalidUploadStateError, UploadExpiredError, UploadNotFoundError

from .access import read_owned_upload
from .config import UploadConfig
from .consts import DEFAULT_CONTENT_TYPE, MAX_EXPIRATION_BATCH_SIZE
from .dtos import CompleteUploadDTO, CreateUploadDTO, UploadAccess, UploadResponse
from .exceptions import FileTooLargeError, InvalidUploadModeError, UploadInitializationConflictError
from .keys import build_staging_key
from .queries import get_upload_grant
from .repositories import UploadSessionRepository
from .resolvers import resolve_part_size, resolve_upload_mode

logger = logging.getLogger(__name__)


async def create_upload(
    auth: Auth,
    dto: CreateUploadDTO,
    scope: AssetScope,
    *,
    upload_id: UUID,
    config: UploadConfig,
    asset_repository: AssetRepository,
    upload_repository: UploadSessionRepository,
    uow: UnitOfWork,
) -> tuple[UploadResponse, bool]:
    """Создаёт медиа-объект и сессию загрузки.

    Возвращает пару ``UploadResponse`` и флаг создания,
    ``True`` если создана новая загрузка, ``False`` - вернули существующую.
    """

    now = datetime.now(UTC)

    ensure_scope_access(auth, scope)

    spec = UploadSpec(filename=dto.filename, size_bytes=dto.size_bytes, content_type=dto.content_type)

    if (existing := await upload_repository.read(upload_id)) is not None:
        asset = await asset_repository.read(existing.asset_id)

        ensure_same_upload(
            upload=existing,
            asset=asset,
            scope=scope,
            actor_id=auth.id,
            spec=spec,
        )
        return UploadResponse.model_validate(existing), False

    if dto.size_bytes > config.max_size_bytes:
        raise FileTooLargeError(size=dto.size_bytes, limit=config.max_size_bytes)

    mode = resolve_upload_mode(dto.size_bytes, config)

    asset = Asset(
        scope=scope,
        created_by=auth.id,
        created_at=now,
        status=AssetStatus.PENDING,
    )

    upload = UploadSession(
        id=upload_id,
        asset_id=asset.id,
        scope=scope,
        spec=spec,
        mode=mode,
        status=UploadStatus.INITIALIZING,
        created_at=now,
        expires_at=now + config.session_ttl,
        part_size_bytes=(
            resolve_part_size(spec.size_bytes, config) if mode is UploadMode.MULTIPART else None
        ),
    )

    if mode is UploadMode.SINGLE:
        upload.open(
            now=now,
            target=UploadTarget(
                blob=BlobRef(
                    storage_id="primary",
                    key=build_staging_key(scope, upload.id),
                ),
            ),
        )

    await asset_repository.create(asset)
    await upload_repository.create(upload)
    await uow.commit()

    return UploadResponse.model_validate(upload), True


async def initialize_multipart_upload(upload: UploadSession, *, storage: MultipartStorage) -> UploadTarget:
    """"""

    if upload.mode is not UploadMode.MULTIPART:
        raise InvalidUploadModeError("Multipart mode required.")

    if upload.status is not UploadStatus.INITIALIZING:
        raise InvalidUploadStateError()

    if upload.is_expired(now=datetime.now(UTC)):
        raise UploadExpiredError("Upload session has expired.")

    storage_key = build_staging_key(upload.scope, upload.id)
    content_type = upload.spec.content_type or DEFAULT_CONTENT_TYPE

    provider_upload_id = await storage.create_multipart_upload(storage_key, content_type)
    return UploadTarget(
        blob=BlobRef(storage_id="primary", key=storage_key),
        provider_upload_id=provider_upload_id,
    )


async def complete_upload(
    auth: Auth,
    upload_id: UUID,
    dto: CompleteUploadDTO,
    scope: AssetScope,
    *,
    asset_repository: AssetRepository,
    upload_repository: UploadSessionRepository,
    outbox: OutboxStore,
    uow: UnitOfWork,
) -> UploadResponse:
    """Инициирует принятие загруженного файла."""

    upload = await read_owned_upload(
        auth,
        upload_id,
        scope,
        asset_repository=asset_repository,
        upload_repository=upload_repository,
    )
    parts = tuple(sorted((part.part_number, part.etag) for part in dto.parts))

    if upload.request_completion(parts=parts, now=datetime.now(UTC)):
        await upload_repository.update(upload)
        await save_events_to_outbox(outbox, upload)
        await uow.commit()

    return UploadResponse.model_validate(upload)


async def open_upload(
    upload_id: UUID,
    scope: AssetScope,
    target: UploadTarget,
    *,
    upload_repository: UploadSessionRepository,
    uow: UnitOfWork,
) -> UploadResponse:
    """Закрепляет физический target за сессией загрузки."""

    if (upload := await upload_repository.read(upload_id)) is None or upload.scope != scope:
        raise UploadNotFoundError(f"Upload session {upload_id!r} was not found.")

    if upload.status is not UploadStatus.INITIALIZING:
        if upload.target != target:
            raise UploadInitializationConflictError()

        return UploadResponse.model_validate(upload)

    upload.open(target=target, now=datetime.now(UTC))
    await upload_repository.update(upload)
    await uow.commit()

    return UploadResponse.model_validate(upload)


async def abort_upload(
    auth: Auth,
    upload_id: UUID,
    scope: AssetScope,
    *,
    upload_repository: UploadSessionRepository,
    asset_repository: AssetRepository,
    outbox: OutboxStore,
    uow: UnitOfWork,
) -> None:
    """Отменяет загрузку и инициирует очистку."""

    upload = await read_owned_upload(
        auth,
        upload_id,
        scope,
        asset_repository=asset_repository,
        upload_repository=upload_repository,
    )

    if upload.status is UploadStatus.ABORTED:
        return

    asset = await get_or_raise_not_found(asset_repository.read, upload.asset_id, Asset)

    if asset.scope != upload.scope:
        raise InvalidStateError("Upload and asset scopes do not match.")

    upload.abort()
    asset.request_deletion(now=datetime.now(UTC))

    await upload_repository.update(upload)
    await asset_repository.update(asset)

    await save_events_to_outbox(outbox, upload, asset)

    await uow.commit()


async def _abort_unclaimed_multipart(target: UploadTarget, *, storage: MultipartStorage) -> None:
    """Best-effort очистка незакреплённой multipart-загрузки."""

    if target.provider_upload_id is None:
        return

    # noinspection PyBroadException
    try:
        await storage.abort_multipart_upload(
            storage_key=target.blob.key,
            upload_id=target.provider_upload_id,
        )
    except Exception:
        logger.exception(
            "Failed to abort unclaimed multipart upload.",
            extra={"storage_id": target.blob.storage_id, "storage_key": target.blob.key},
        )


async def attach_upload_target(
    upload_id: UUID,
    scope: AssetScope,
    target: UploadTarget,
    *,
    upload_repository: UploadSessionRepository,
    storage: MultipartStorage,
    uow: UnitOfWork,
) -> UploadResponse:
    """Разрешает состояние загрузки в случае конфликта версий (race condition)."""

    try:
        return await open_upload(
            upload_id,
            scope,
            target,
            upload_repository=upload_repository,
            uow=uow,
        )
    except (ConcurrentModificationError, UploadInitializationConflictError, UploadExpiredError):
        await uow.rollback()

    if (current := await upload_repository.read(upload_id)) is None or current.scope != scope:
        await uow.rollback()
        raise UploadNotFoundError(f"Upload session {upload_id!r} was not found.")

    response = UploadResponse.model_validate(current)
    current_target = current.target

    initializing = current.status is UploadStatus.INITIALIZING
    expired = current.is_expired(now=datetime.now(UTC))

    await uow.rollback()

    if current_target != target:
        await _abort_unclaimed_multipart(target, storage=storage)

    if initializing and not expired:
        raise ConcurrentModificationError("Upload initialization has not completed.")

    return response


async def prepare_upload(
    auth: Auth,
    dto: CreateUploadDTO,
    scope: AssetScope,
    *,
    upload_id: UUID,
    config: UploadConfig,
    asset_repository: AssetRepository,
    upload_repository: UploadSessionRepository,
    storage: ObjectStorage,
    multipart_storage: MultipartStorage,
    uow: UnitOfWork,
) -> tuple[UploadAccess, bool]:
    """Подготавливает загрузку и выдаёт разрешение."""

    upload, created = await create_upload(
        auth,
        dto,
        scope,
        upload_id=upload_id,
        config=config,
        asset_repository=asset_repository,
        upload_repository=upload_repository,
        uow=uow,
    )

    if not created:
        await uow.rollback()

    if upload.expires_at <= datetime.now(UTC):
        return UploadAccess(upload=upload), created

    if upload.status is UploadStatus.INITIALIZING:
        session = await read_owned_upload(
            auth,
            upload.id,
            scope,
            asset_repository=asset_repository,
            upload_repository=upload_repository,
        )
        # Завершение read-only транзакции перед S3.
        await uow.rollback()

        if session.status is UploadStatus.INITIALIZING:
            target = await initialize_multipart_upload(session, storage=multipart_storage)
            upload = await attach_upload_target(
                upload.id,
                scope,
                target,
                upload_repository=upload_repository,
                storage=multipart_storage,
                uow=uow,
            )
        else:
            upload = UploadResponse.model_validate(session)

    if upload.status is not UploadStatus.OPEN:
        return UploadAccess(upload=upload), created

    try:
        grant = await get_upload_grant(
            auth,
            upload.id,
            scope,
            upload_repository=upload_repository,
            asset_repository=asset_repository,
            storage=storage,
            config=config,
        )
    except UploadExpiredError:
        return UploadAccess(upload=upload), created

    return UploadAccess(upload=upload, grant=grant), created


async def expire_uploads_batch(
    *,
    limit: int,
    upload_repository: UploadSessionRepository,
    asset_repository: AssetRepository,
    outbox: OutboxStore,
    uow: UnitOfWork,
) -> int:
    """Помечает просроченные загрузки и инициирует очистку.

    Trade-off: ошибка одного агрегата откатит весь batch.
    Обеспечивает строгую атомарность и помогает обнаруживать нарушения инвариантов.
    """

    if not 1 <= limit <= MAX_EXPIRATION_BATCH_SIZE:
        raise ValueError("Invalid expiration batch size.")

    now = datetime.now(UTC)

    uploads = await upload_repository.find_expired(now=now, limit=limit)

    if not uploads:
        return 0

    processed = 0

    for upload in uploads:
        if upload.status not in {UploadStatus.INITIALIZING, UploadStatus.OPEN}:
            continue

        if not upload.is_expired(now=now):
            continue

        asset = await get_or_raise_not_found(asset_repository.read, upload.asset_id, Asset)

        if asset.scope != upload.scope:
            raise InvalidStateError("Upload and asset scopes do not match.")

        if asset.status is not AssetStatus.PENDING:
            raise InvalidStateError("Expired upload has an unexpected asset status.")

        upload.expire(now=now)
        asset.request_deletion(now=now)

        await upload_repository.update(upload)
        await asset_repository.update(asset)

        await save_events_to_outbox(outbox, upload, asset)

        processed += 1

    await uow.commit()

    return processed


__all__ = [
    "abort_upload",
    "complete_upload",
    "create_upload",
    "expire_uploads_batch",
    "initialize_multipart_upload",
    "open_upload",
    "prepare_upload",
]
