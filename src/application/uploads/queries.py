from datetime import UTC, datetime, timedelta
from uuid import UUID

from ddf.application.storage import MultipartStorage, ObjectStorage
from ddf.domain.exceptions import InvalidStateError

from src.application.assets.repositories import AssetRepository
from src.application.auth import Auth
from src.domain.assets.vo import AssetScope
from src.domain.uploads.logic import validate_part_numbers
from src.domain.uploads.types import UploadMode

from .access import read_owned_upload
from .config import UploadConfig
from .consts import DEFAULT_CONTENT_TYPE
from .dtos import SignUploadPartsDTO, UploadedPartResponse, UploadResponse
from .exceptions import InvalidUploadModeError
from .grants import MultipartUploadGrant, PutUploadGrant, UploadGrant, UploadPartGrant
from .repositories import UploadSessionRepository
from .resolvers import resolve_grant_ttl


async def get_upload(
    auth: Auth,
    upload_id: UUID,
    scope: AssetScope,
    *,
    upload_repository: UploadSessionRepository,
    asset_repository: AssetRepository,
) -> UploadResponse:
    upload = await read_owned_upload(
        auth,
        upload_id,
        scope,
        asset_repository=asset_repository,
        upload_repository=upload_repository,
    )
    return UploadResponse.model_validate(upload)


async def get_upload_grant(
    auth: Auth,
    upload_id: UUID,
    scope: AssetScope,
    *,
    upload_repository: UploadSessionRepository,
    asset_repository: AssetRepository,
    storage: ObjectStorage,
    config: UploadConfig,
) -> UploadGrant:
    """Выдаёт временное разрешение на загрузку."""

    upload = await read_owned_upload(
        auth,
        upload_id,
        scope,
        asset_repository=asset_repository,
        upload_repository=upload_repository,
    )

    now = datetime.now(UTC)
    target = upload.ensure_open(now=now)

    if upload.mode is UploadMode.MULTIPART:
        if upload.part_size_bytes is None:
            raise InvalidStateError("Multipart upload has no part size.")

        return MultipartUploadGrant(
            part_size_bytes=upload.part_size_bytes,
            part_count=upload.part_count,
            expires_at=upload.expires_at,
        )

    expires_in = resolve_grant_ttl(upload, config=config, now=now)
    content_type = upload.spec.content_type or DEFAULT_CONTENT_TYPE

    url = await storage.create_upload_url(
        storage_key=target.blob.key,
        content_type=content_type,
        expires_in=expires_in,
    )

    return PutUploadGrant(
        url=url,
        headers={"Content-Type": content_type},
        expires_at=now + timedelta(seconds=expires_in),
    )


async def sign_upload_parts(
    auth: Auth,
    upload_id: UUID,
    dto: SignUploadPartsDTO,
    scope: AssetScope,
    *,
    upload_repository: UploadSessionRepository,
    asset_repository: AssetRepository,
    storage: MultipartStorage,
    config: UploadConfig,
) -> list[UploadPartGrant]:
    """"""

    upload = await read_owned_upload(
        auth,
        upload_id,
        scope,
        asset_repository=asset_repository,
        upload_repository=upload_repository,
    )

    now = datetime.now(UTC)
    target = upload.ensure_open(now=now)

    validate_part_numbers(upload, dto.part_numbers)

    if target.provider_upload_id is None:
        raise InvalidStateError("Multipart upload has no provider upload ID.")

    grants: list[UploadPartGrant] = []

    for number in dto.part_numbers:  # Нужно замерить, мб использовать asyncio.gather
        now = datetime.now(UTC)

        expires_in = resolve_grant_ttl(upload, config=config, now=now)
        url = await storage.create_upload_part_url(
            storage_key=target.blob.key,
            upload_id=target.provider_upload_id,
            part_number=number,
            expires_in=expires_in,
        )
        grants.append(
            UploadPartGrant(
                part_number=number,
                url=url,
                expires_at=now + timedelta(seconds=expires_in),
            ),
        )

    return grants


async def list_uploaded_parts(
    auth: Auth,
    upload_id: UUID,
    scope: AssetScope,
    *,
    upload_repository: UploadSessionRepository,
    asset_repository: AssetRepository,
    storage: MultipartStorage,
) -> list[UploadedPartResponse]:
    """Получение уже загруженных частей.

    Например, пользователь отправляет видео и закрывает вкладку или теряет подключение.
    После возвращения не нужно загружать весь файл заново.
    """

    upload = await read_owned_upload(
        auth,
        upload_id,
        scope,
        asset_repository=asset_repository,
        upload_repository=upload_repository,
    )

    target = upload.ensure_open(now=datetime.now(UTC))

    if upload.mode is not UploadMode.MULTIPART or target.provider_upload_id is None:
        raise InvalidUploadModeError("Multipart upload mode is required.")

    parts = await storage.list_multipart_parts(
        storage_key=target.blob.key,
        upload_id=target.provider_upload_id,
    )

    return [
        UploadedPartResponse(part_number=part.part_number, etag=part.etag, size_bytes=part.size_bytes)
        for part in parts
    ]


__all__ = ["get_upload", "get_upload_grant", "list_uploaded_parts", "sign_upload_parts"]
