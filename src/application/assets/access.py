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
) -> Asset:
    ensure_scope_access(auth, scope)

    if (asset := await asset_repository.read(asset_id)) is None or asset.scope != scope:
        raise NotFoundError(f"Asset {asset_id!r} was not found.")

    return asset
