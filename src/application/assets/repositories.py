from ddf.application.repositories import LockableRepository, Repository

from src.domain.assets.models import Asset

type AssetRepository = Repository[Asset] | LockableRepository[Asset]

__all__ = ["AssetRepository"]
