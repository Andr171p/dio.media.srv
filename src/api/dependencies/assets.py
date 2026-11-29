from typing import Annotated

from uuid import UUID

from fastapi import Depends, Header

from src.api.dependencies.auth import CurrentAuth
from src.api.dependencies.db import DBSession
from src.application.assets import AssetRepository, AssetResponse, DownloadConfig, read_scoped_asset
from src.application.auth import PermissionDeniedError
from src.domain.assets.vo import AssetScope
from src.infra.database.repositories import SqlAlchemyAssetRepository

download_config = DownloadConfig()

CurrentNamespace = Annotated[
    str,
    Header(
        alias="X-Media-Namespace",
        min_length=1,
        max_length=64,
        pattern=r"^[a-z][a-z0-9-]*$",
        description="Namespace продукта DIOS.",
    ),
]


def get_asset_repository(session: DBSession) -> AssetRepository:
    return SqlAlchemyAssetRepository(session)


AssetRepositoryDep = Annotated[AssetRepository, Depends(get_asset_repository)]


def get_current_asset_scope(auth: CurrentAuth, namespace: CurrentNamespace) -> AssetScope:
    if auth.user is None:
        raise PermissionDeniedError("Organization context is required.")

    return AssetScope(organization_id=auth.user.organization_id, namespace=namespace)


CurrentAssetScope = Annotated[AssetScope, Depends(get_current_asset_scope)]


async def get_asset(
    auth: CurrentAuth,
    asset_id: UUID,
    scope: CurrentAssetScope,
    asset_repository: AssetRepositoryDep,
) -> AssetResponse:
    asset = await read_scoped_asset(auth, asset_id, scope, asset_repository=asset_repository)
    return AssetResponse.model_validate(asset)


asset_depends = Depends(get_asset)


__all__ = ["AssetRepositoryDep", "CurrentAssetScope", "asset_depends", "download_config"]
