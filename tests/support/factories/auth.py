from uuid import UUID, uuid4

from src.application.auth import Auth, AuthType, AuthUser

STUB_ORGANIZATION_ID = UUID("00000000-0000-0000-0000-000000000000")


def build_auth_user(
    *,
    user_id: UUID | None = None,
    email: str = "user@example.com",
    organization_id: UUID | None = None,
    roles: frozenset[str] | None = None,
) -> AuthUser:
    user_id = user_id or uuid4()
    return AuthUser(
        id=user_id,
        type=AuthType.USER,
        user=Auth.User(
            id=user_id,
            email=email,
            organization_id=organization_id or STUB_ORGANIZATION_ID,
            roles=roles or frozenset(),
        ),
    )


def build_auth(
    *,
    auth_id: UUID | None = None,
    auth_type: AuthType = AuthType.CLIENT,
    user: Auth.User | None = None,
) -> Auth:
    return Auth(
        id=auth_id or uuid4(),
        type=auth_type,
        user=user,
    )


def build_service_auth(*, auth_id: UUID | None = None) -> Auth:
    return build_auth(auth_id=auth_id, auth_type=AuthType.CLIENT, user=None)
