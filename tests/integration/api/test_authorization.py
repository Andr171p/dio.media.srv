from http import HTTPStatus
from uuid import uuid4

import pytest
from httpx import AsyncClient

from src.api.dependencies.auth import get_current_auth
from src.application.uploads.config import MiB
from tests.integration.helpers import assets_url, create_upload_body, response_error_code, uploads_url
from tests.support.factories.auth import STUB_ORGANIZATION_ID, build_auth_user

pytestmark = [pytest.mark.integration, pytest.mark.security]

SINGLE_UPLOAD_BYTES = 4 * MiB


async def test_missing_token_returns_unauthorized(app, api_client: AsyncClient, user_headers: dict[str, str]) -> None:
    app.dependency_overrides.pop(get_current_auth, None)
    headers = {k: v for k, v in user_headers.items() if k != "Authorization"}

    response = await api_client.get(assets_url(uuid4()), headers=headers)
    assert response.status_code == HTTPStatus.UNAUTHORIZED
    assert response_error_code(response.json()) == "unauthorized"


def test_other_organization_scope_access_denied() -> None:
    from src.application.assets.access import ensure_scope_access
    from src.application.auth import PermissionDeniedError
    from tests.support.factories.assets import build_asset_scope

    auth = build_auth_user(email="scope-mismatch@example.com")
    scope = build_asset_scope(organization_id=uuid4())

    with pytest.raises(PermissionDeniedError, match="Organization access denied"):
        ensure_scope_access(auth, scope)


async def test_other_user_upload_not_found(
    api_client: AsyncClient,
    user_headers: dict[str, str],
    another_user_auth,
    auth_headers_factory,
    bind_auth,
) -> None:
    upload_id = uuid4()
    created = await api_client.put(
        uploads_url(upload_id),
        headers=user_headers,
        json=create_upload_body(filename="owned.bin", size_bytes=SINGLE_UPLOAD_BYTES),
    )
    assert created.status_code == HTTPStatus.CREATED

    bind_auth(another_user_auth)
    response = await api_client.get(
        uploads_url(upload_id),
        headers=auth_headers_factory(another_user_auth),
    )
    assert response.status_code == HTTPStatus.NOT_FOUND
    assert response_error_code(response.json()) == "upload_not_found"


async def test_legacy_admin_note_optional() -> None:
    """Service/admin routers are empty in P0; documented for future service API tests."""
    assert STUB_ORGANIZATION_ID is not None
