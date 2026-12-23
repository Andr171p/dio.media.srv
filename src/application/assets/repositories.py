from typing import Protocol

from ddf.application.repositories import LockableRepository, Repository

from src.domain.assets.models import Asset


class AssetRepository(Repository[Asset], LockableRepository[Asset], Protocol): ...


__all__ = ["AssetRepository"]
