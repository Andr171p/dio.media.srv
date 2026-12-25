"""Service API медиа-объектов для соседних сервисов DIOS."""

from uuid import UUID

from fastapi import APIRouter, Response, status

from src.api.dependencies.assets import AssetRepositoryDep, CurrentAssetScope, download_config
from src.api.dependencies.auth import CurrentClient
from src.api.dependencies.storage import s3_client
from src.application.assets import (
    AssetResponse,
    BatchAssetsDTO,
    BatchAssetsResponse,
    BatchDownloadDTO,
    BatchDownloadResponse,
    DownloadDTO,
    DownloadGrant,
    queries,
    read_scoped_asset,
)

router = APIRouter(prefix="/assets", tags=["Assets"])


@router.get("/{asset_id}", status_code=status.HTTP_200_OK, summary="Получить медиа-объект")
async def get_asset(
    asset_id: UUID,
    auth: CurrentClient,
    scope: CurrentAssetScope,
    asset_repository: AssetRepositoryDep,
) -> AssetResponse:
    asset = await read_scoped_asset(
        auth,
        asset_id,
        scope,
        asset_repository=asset_repository,
        owned_only=False,
    )
    return AssetResponse.model_validate(asset)


@router.post(
    "/batch",
    status_code=status.HTTP_200_OK,
    summary="Получение метаданных и статусов нескольких медиа-объектов",
)
async def get_assets(
    auth: CurrentClient,
    dto: BatchAssetsDTO,
    scope: CurrentAssetScope,
    asset_repository: AssetRepositoryDep,
) -> BatchAssetsResponse:
    return await queries.get_assets(
        auth,
        dto,
        scope,
        asset_repository=asset_repository,
        owned_only=False,
    )


@router.post(
    "/{asset_id}/download",
    status_code=status.HTTP_200_OK,
    summary="Получить разрешение на скачивание",
)
async def resolve_download(
    response: Response,
    auth: CurrentClient,
    asset_id: UUID,
    dto: DownloadDTO,
    scope: CurrentAssetScope,
    asset_repository: AssetRepositoryDep,
) -> DownloadGrant:
    grant = await queries.resolve_download(
        auth,
        asset_id,
        dto,
        scope,
        asset_repository=asset_repository,
        storage=s3_client,
        config=download_config,
        owned_only=False,
    )
    response.headers["Cache-Control"] = "no-store"
    return grant


@router.post(
    "/downloads/batch",
    status_code=status.HTTP_200_OK,
    summary="Получение нескольких разрешений на скачивание",
)
async def resolve_downloads(
    response: Response,
    auth: CurrentClient,
    dto: BatchDownloadDTO,
    scope: CurrentAssetScope,
    asset_repository: AssetRepositoryDep,
) -> BatchDownloadResponse:
    grants = await queries.resolve_downloads(
        auth,
        dto,
        scope,
        asset_repository=asset_repository,
        storage=s3_client,
        config=download_config,
        owned_only=False,
    )
    response.headers["Cache-Control"] = "no-store"
    return grants
