from http import HTTPStatus
from uuid import uuid4

from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from src.application.auth import AuthUser
from tests.factories.assets import build_asset_scope
from tests.factories.assets import build_quarantined_asset
from tests.integration.conftest import persist_asset
from tests.integration.helpers import assets_url


async def test_get_own_asset(
    api_client: AsyncClient,
    user_headers: dict[str, str],
    seed_ready_asset,
) -> None:
    response = await api_client.get(assets_url(seed_ready_asset.id), headers=user_headers)
    assert response.status_code == HTTPStatus.OK
    assert response.json()["id"] == str(seed_ready_asset.id)
    assert response.json()["status"] == "ready"


async def test_get_missing_asset_404(api_client: AsyncClient, user_headers: dict[str, str]) -> None:
    response = await api_client.get(assets_url(uuid4()), headers=user_headers)
    assert response.status_code == HTTPStatus.NOT_FOUND


async def test_get_other_user_asset_404(
    api_client: AsyncClient,
    another_user_auth: AuthUser,
    auth_headers_factory,
    bind_auth,
    database: async_sessionmaker[AsyncSession],
    organization_id,
    namespace: str,
    user_auth: AuthUser,
) -> None:
    scope = build_asset_scope(organization_id=organization_id, namespace=namespace)
    foreign = build_quarantined_asset(scope=scope, created_by=user_auth.id)
    await persist_asset(database, foreign)

    bind_auth(another_user_auth)
    headers = auth_headers_factory(another_user_auth)
    response = await api_client.get(assets_url(foreign.id), headers=headers)
    assert response.status_code == HTTPStatus.NOT_FOUND


async def test_get_quarantined_asset_readable(
    api_client: AsyncClient,
    user_headers: dict[str, str],
    seed_quarantined_asset,
) -> None:
    response = await api_client.get(assets_url(seed_quarantined_asset.id), headers=user_headers)
    assert response.status_code == HTTPStatus.OK
    assert response.json()["status"] == "quarantined"