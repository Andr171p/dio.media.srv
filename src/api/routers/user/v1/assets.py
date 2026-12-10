from uuid import UUID

from fastapi import APIRouter, Response, status

from src.api.dependencies.assets import AssetRepositoryDep, CurrentAssetScope, asset_depends, download_config
from src.api.dependencies.auth import CurrentUser
from src.api.dependencies.db import DBSession, OutboxDep
from src.api.dependencies.processing import ProcessingJobRepositoryDep
from src.api.dependencies.storage import s3_client
from src.application.assets import (
    AssetResponse,
    BatchAssetsDTO,
    BatchAssetsResponse,
    BatchDownloadDTO,
    BatchDownloadResponse,
    DownloadDTO,
    DownloadGrant,
    commands,
    queries,
)
from src.domain.assets.types import AssetStatus

router = APIRouter(prefix="/assets", tags=["Assets"])


@router.get("/{asset_id}", status_code=status.HTTP_200_OK, summary="Получить медиа-объект")  # noqa: FAST003
async def get_asset(asset: AssetResponse = asset_depends) -> AssetResponse:
    return asset


@router.post(
    "/batch",
    status_code=status.HTTP_200_OK,
    summary="Получение метаданных и статусов нескольких медиа-объектов",
)
async def get_assets(
    auth: CurrentUser,
    dto: BatchAssetsDTO,
    scope: CurrentAssetScope,
    asset_repository: AssetRepositoryDep,
) -> BatchAssetsResponse:
    return await queries.get_assets(auth, dto, scope, asset_repository=asset_repository)


@router.post(
    "/{asset_id}/download",
    status_code=status.HTTP_200_OK,
    summary="Получить разрешение на скачивание",
)
async def resolve_download(
    response: Response,
    auth: CurrentUser,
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
    auth: CurrentUser,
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
    )
    response.headers["Cache-Control"] = "no-store"
    return grants


@router.delete(
    "/{asset_id}",
    status_code=status.HTTP_202_ACCEPTED,
    responses={status.HTTP_204_NO_CONTENT: {"description": "Медиа-объект уже был удалён"}},
    summary="Удалить медиа-объект",
)
async def delete_asset(
    asset_id: UUID,
    auth: CurrentUser,
    scope: CurrentAssetScope,
    asset_repository: AssetRepositoryDep,
    job_repository: ProcessingJobRepositoryDep,
    outbox: OutboxDep,
    db: DBSession,
) -> Response:
    asset_status = await commands.delete_asset(
        auth,
        asset_id,
        scope,
        asset_repository=asset_repository,
        job_repository=job_repository,
        outbox=outbox,
        uow=db,
    )

    if asset_status is AssetStatus.DELETED:
        return Response(status_code=status.HTTP_204_NO_CONTENT)

    return Response(
        status_code=status.HTTP_202_ACCEPTED,
        headers={"Location": f"/api/user/v1/assets/{asset_id}"},
    )
