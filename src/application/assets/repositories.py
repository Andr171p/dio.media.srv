from ddf.application.repositories import Repository

from src.domain.assets.models import Asset

type AssetRepository = Repository[Asset]

__all__ = ["AssetRepository"]
