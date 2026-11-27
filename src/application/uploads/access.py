from src.application.auth import Auth, PermissionDeniedError
from src.domain.assets.vo import AssetScope


def ensure_scope_access(auth: Auth, scope: AssetScope) -> None:
    if auth.user is not None and auth.user.organization_id != scope.organization_id:
        raise PermissionDeniedError("Organization access denied.")
