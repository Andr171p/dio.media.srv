"""ASGI entry for managed E2E — auth via dependency_overrides (no production stub)."""

from uuid import UUID

from tests.e2e.harness.env import apply_e2e_env
from tests.e2e.harness.magic_stub import ensure_libmagic

apply_e2e_env()
ensure_libmagic()

from src.api.app import app  # noqa: E402
from src.api.dependencies.auth import get_current_auth  # noqa: E402
from src.application.auth import Auth, AuthType  # noqa: E402

E2E_USER_ID = UUID("22222222-2222-2222-2222-222222222222")


def _e2e_auth() -> Auth:
    return Auth(
        id=E2E_USER_ID,
        type=AuthType.USER,
        user=Auth.User(
            id=E2E_USER_ID,
            email="e2e-tests@example.com",
            roles=frozenset(),
        ),
    )


app.dependency_overrides[get_current_auth] = _e2e_auth
