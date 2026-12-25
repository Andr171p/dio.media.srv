from uuid import UUID

from ddf.application.exceptions import NotFoundError

from src.application.assets.repositories import AssetRepository
from src.application.auth import Auth, PermissionDeniedError
from src.domain.assets.models import Asset
from src.domain.assets.vo import AssetScope


def ensure_scope_access(auth: Auth, scope: AssetScope) -> None:
    if auth.user is not None and auth.user.organization_id != scope.organization_id:
        raise PermissionDeniedError("Organization access denied.")


async def read_scoped_asset(
    auth: Auth,
    asset_id: UUID,
    scope: AssetScope,
    *,
    asset_repository: AssetRepository,
    owned_only: bool = True,
) -> Asset:
    """Читает ``Asset`` в указанном scope.

    ``owned_only`` со значением ``False`` стоит использовать для service-to-service.
    """

    ensure_scope_access(auth, scope)

    if (asset := await asset_repository.read(asset_id)) is None or asset.scope != scope:
        raise NotFoundError(f"Asset {asset_id!r} was not found.")

    if owned_only and auth.user is not None and asset.created_by != auth.id:
        raise NotFoundError(f"Asset {asset_id!r} was not found.")

    return asset


async def read_scoped_assets(
    auth: Auth,
    asset_ids: tuple[UUID, ...],
    scope: AssetScope,
    *,
    asset_repository: AssetRepository,
    owned_only: bool = True,
) -> dict[UUID, Asset]:
    """Читает доступные медиа-объекты одним batch-запросом.

    ``owned_only`` с значением ``False`` стоит использовать для service-to-service.
    """

    ensure_scope_access(auth, scope)

    unique_ids = tuple(dict.fromkeys(asset_ids))
    assets = await asset_repository.get_by_ids(unique_ids)

    return {
        asset.id: asset for asset in assets if asset.scope == scope and (not owned_only or asset.created_by == auth.id)
    }
