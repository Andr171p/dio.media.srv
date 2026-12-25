from datetime import UTC, datetime, timedelta
from uuid import UUID

from ddf.application.storage import ContentDisposition, ObjectStorage, build_content_disposition
from ddf.domain.exceptions import InvalidStateError

from src.application.auth import Auth
from src.domain.assets import Asset, AssetScope
from src.domain.assets.exceptions import AssetNotReadyError

from .access import read_scoped_asset, read_scoped_assets
from .config import DownloadConfig
from .dtos import (
    AssetDownload,
    AssetResponse,
    BatchAssetsDTO,
    BatchAssetsResponse,
    BatchDownloadDTO,
    BatchDownloadResponse,
    DownloadDTO,
)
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


async def _create_download_grant(
    asset: Asset,
    *,
    disposition: ContentDisposition,
    storage: ObjectStorage,
    config: DownloadConfig,
) -> DownloadGrant:
    if not asset.is_ready:
        raise AssetNotReadyError(asset.id, status=asset.status)

    if asset.blob is None or asset.meta is None:
        raise InvalidStateError("Ready asset has no blob or metadata.")

    disposition = _resolve_content_disposition(
        disposition,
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


async def resolve_download(
    auth: Auth,
    asset_id: UUID,
    dto: DownloadDTO,
    scope: AssetScope,
    *,
    asset_repository: AssetRepository,
    storage: ObjectStorage,
    config: DownloadConfig,
    owned_only: bool = True,
) -> DownloadGrant:
    """Выдаёт временное разрешение на скачивание ``Asset``."""
    asset = await read_scoped_asset(
        auth,
        asset_id,
        scope,
        asset_repository=asset_repository,
        owned_only=owned_only,
    )
    return await _create_download_grant(
        asset,
        disposition=dto.disposition,
        storage=storage,
        config=config,
    )


async def resolve_downloads(
    auth: Auth,
    dto: BatchDownloadDTO,
    scope: AssetScope,
    *,
    asset_repository: AssetRepository,
    storage: ObjectStorage,
    config: DownloadConfig,
    owned_only: bool = True,
) -> BatchDownloadResponse:
    """Выдаёт разрешения на скачивание нескольких ``Asset``.

    Для service-to-service передавайте ``owned_only=False``.
    """

    asset_ids = tuple(dict.fromkeys(dto.asset_ids))

    assets_by_id = await read_scoped_assets(
        auth,
        asset_ids,
        scope,
        asset_repository=asset_repository,
        owned_only=owned_only,
    )

    downloads: list[AssetDownload] = []
    unavailable: list[UUID] = []

    for asset_id in asset_ids:
        asset = assets_by_id.get(asset_id)

        if asset is None or not asset.is_ready:
            unavailable.append(asset_id)
            continue

        grant = await _create_download_grant(
            asset,
            disposition=dto.disposition,
            storage=storage,
            config=config,
        )

        downloads.append(AssetDownload(asset_id=asset_id, grant=grant))

    return BatchDownloadResponse(downloads=downloads, unavailable_asset_ids=unavailable)


async def get_assets(
    auth: Auth,
    dto: BatchAssetsDTO,
    scope: AssetScope,
    *,
    asset_repository: AssetRepository,
    owned_only: bool = True,
) -> BatchAssetsResponse:
    """Получает метаданные нескольких медиа-объектов."""

    asset_ids = tuple(dict.fromkeys(dto.asset_ids))

    assets_by_id = await read_scoped_assets(
        auth,
        asset_ids,
        scope,
        asset_repository=asset_repository,
        owned_only=owned_only,
    )

    assets: list[AssetResponse] = []
    unavailable: list[UUID] = []

    for asset_id in asset_ids:
        if (asset := assets_by_id.get(asset_id)) is None:
            unavailable.append(asset_id)
            continue

        assets.append(AssetResponse.model_validate(asset))

    return BatchAssetsResponse(assets=assets, unavailable_asset_ids=unavailable)


__all__ = ["get_assets", "resolve_download", "resolve_downloads"]
