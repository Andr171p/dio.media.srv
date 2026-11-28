from typing import Annotated

from fastapi import Depends

from src.api.dependencies.db import DBSession
from src.application.assets.repositories import AssetRepository
from src.infra.database.repositories import SqlAlchemyAssetRepository


def get_asset_repository(session: DBSession) -> AssetRepository:
    return SqlAlchemyAssetRepository(session)


AssetRepositoryDep = Annotated[AssetRepository, Depends(get_asset_repository)]

__all__ = ["AssetRepositoryDep"]
