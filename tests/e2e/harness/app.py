"""ASGI entry for managed E2E — auth via dependency_overrides (no production stub)."""

from uuid import UUID

from starlette.requests import Request

from tests.e2e.harness.env import apply_e2e_env
from tests.e2e.harness.magic_stub import ensure_libmagic

apply_e2e_env()
ensure_libmagic()

from src.api.app import app  # noqa: E402
from src.api.dependencies.auth import get_current_auth  # noqa: E402
from src.application.auth import Auth, AuthType  # noqa: E402

E2E_USER_ID = UUID("22222222-2222-2222-2222-222222222222")
E2E_ORG_ID = UUID("00000000-0000-0000-0000-000000000000")


def _e2e_auth(request: Request) -> Auth:
    """Optional ``X-E2E-User-Id`` / ``X-E2E-Organization-Id`` for isolation tests."""

    user_header = request.headers.get("x-e2e-user-id")
    org_header = request.headers.get("x-e2e-organization-id")
    user_id = UUID(user_header) if user_header else E2E_USER_ID
    org_id = UUID(org_header) if org_header else E2E_ORG_ID
    return Auth(
        id=user_id,
        type=AuthType.USER,
        user=Auth.User(
            id=user_id,
            email="e2e-tests@example.com",
            organization_id=org_id,
            roles=frozenset(),
        ),
    )


app.dependency_overrides[get_current_auth] = _e2e_auth
