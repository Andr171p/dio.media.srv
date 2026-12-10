from collections.abc import Callable
from uuid import UUID

import pytest

from src.application.auth import Auth, AuthType, AuthUser
from tests.support.factories.auth import STUB_ORGANIZATION_ID, build_auth_user, build_service_auth

DEFAULT_NAMESPACE = "media-tests"


@pytest.fixture
def organization_id() -> UUID:
    return STUB_ORGANIZATION_ID


@pytest.fixture
def namespace() -> str:
    return DEFAULT_NAMESPACE


@pytest.fixture
def user_auth(organization_id: UUID) -> AuthUser:
    return build_auth_user(organization_id=organization_id, email="owner@example.com")


@pytest.fixture
def another_user_auth(organization_id: UUID) -> AuthUser:
    return build_auth_user(organization_id=organization_id, email="other@example.com")


@pytest.fixture
def admin_auth(organization_id: UUID) -> AuthUser:
    return build_auth_user(
        organization_id=organization_id,
        email="admin@example.com",
        roles=frozenset({"admin"}),
    )


@pytest.fixture
def another_organization_auth() -> AuthUser:
    return build_auth_user(email="foreign@example.com")


@pytest.fixture
def service_auth() -> Auth:
    return build_service_auth()


@pytest.fixture
def auth_headers_factory(namespace: str) -> Callable[[Auth], dict[str, str]]:
    def factory(auth: Auth, *, media_namespace: str | None = None) -> dict[str, str]:
        return {
            "Authorization": f"Bearer test-token-{auth.id}",
            "X-Media-Namespace": media_namespace or namespace,
            "Content-Type": "application/json",
        }

    return factory


@pytest.fixture
def user_headers(user_auth: AuthUser, auth_headers_factory: Callable[[Auth], dict[str, str]]) -> dict[str, str]:
    return auth_headers_factory(user_auth)
