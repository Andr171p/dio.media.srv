"""ASGI entrypoint for local load smoke — auth через dependency_overrides, без stub в сервисе.

Запуск:
    uvicorn tests.load.harness.app:app --host 127.0.0.1 --port 8000
"""

from uuid import UUID

from tests.e2e.harness.env import apply_e2e_env
from tests.e2e.harness.magic_stub import ensure_libmagic

apply_e2e_env()
ensure_libmagic()

from src.api.app import app  # noqa: E402
from src.api.dependencies.auth import get_current_auth  # noqa: E402
from src.application.auth import Auth, AuthType  # noqa: E402

LOAD_USER_ID = UUID("11111111-1111-1111-1111-111111111111")


def _load_auth() -> Auth:
    return Auth(
        id=LOAD_USER_ID,
        type=AuthType.USER,
        user=Auth.User(
            id=LOAD_USER_ID,
            email="load-tests@example.com",
            roles=frozenset(),
        ),
    )


app.dependency_overrides[get_current_auth] = _load_auth
