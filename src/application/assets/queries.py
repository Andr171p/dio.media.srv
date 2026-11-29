from datetime import UTC, datetime, timedelta
from uuid import UUID

from ddf.application.storage import ContentDisposition, ObjectStorage, build_content_disposition
from ddf.domain.exceptions import InvalidStateError

from src.application.auth import Auth
from src.domain.assets.exceptions import AssetNotReadyError
from src.domain.assets.vo import AssetScope

from .access import read_scoped_asset
from .config import DownloadConfig
from .dtos import DownloadDTO
from .grants import DownloadGrant
from .repositories import AssetRepository


def _resolve_content_disposition(
    requested: ContentDisposition,
    *,
    content_type: str,
    config: DownloadConfig,
) -> ContentDisposition:
    if requested is ContentDisposition.INLINE and content_type in config.inline_content_types:
        return ContentDisposition.INLINE

    return ContentDisposition.ATTACHMENT


async def resolve_download(
    auth: Auth,
    asset_id: UUID,
    dto: DownloadDTO,
    scope: AssetScope,
    *,
    asset_repository: AssetRepository,
    storage: ObjectStorage,
    config: DownloadConfig,
) -> DownloadGrant:
    """Выдаёт временное разрешение на скачивание ``Asset``."""

    asset = await read_scoped_asset(auth, asset_id, scope, asset_repository=asset_repository)

    if not asset.is_ready:
        raise AssetNotReadyError(asset.id, status=asset.status)

    if asset.blob is None or asset.meta is None:
        raise InvalidStateError("Ready asset has no blob or metadata.")

    disposition = _resolve_content_disposition(
        dto.disposition,
        content_type=asset.meta.content_type,
        config=config,
    )

    now = datetime.now(UTC)
    expires_in = int(config.grant_ttl.total_seconds())

    url = await storage.create_download_url(
        storage_key=asset.blob.key,
        version_id=asset.blob.version_id,
        content_type=asset.meta.content_type,
        content_disposition=build_content_disposition(disposition, asset.meta.filename),
        expires_in=expires_in,
    )
    return DownloadGrant(url=url, expires_at=now + timedelta(seconds=expires_in))
