from http import HTTPStatus
from uuid import uuid4

from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from tests.factories.assets import build_asset
from tests.factories.auth import build_auth_user
from tests.integration.conftest import persist_asset
from tests.fixtures.application import API_PREFIX
from tests.factories.assets import build_asset_scope


async def test_batch_get_partial_success(
    api_client: AsyncClient,
    user_headers: dict[str, str],
    seed_ready_asset,
    seed_quarantined_asset,
) -> None:
    missing = uuid4()
    response = await api_client.post(
        f"{API_PREFIX}/assets/batch",
        headers=user_headers,
        json={"assetIds": [str(seed_ready_asset.id), str(seed_quarantined_asset.id), str(missing)]},
    )
    assert response.status_code == HTTPStatus.OK
    body = response.json()
    assert len(body["assets"]) == 2
    assert str(missing) in body["unavailableAssetIds"]


async def test_batch_get_dedupes_ids(
    api_client: AsyncClient,
    user_headers: dict[str, str],
    seed_ready_asset,
) -> None:
    asset_id = str(seed_ready_asset.id)
    response = await api_client.post(
        f"{API_PREFIX}/assets/batch",
        headers=user_headers,
        json={"assetIds": [asset_id, asset_id]},
    )
    assert response.status_code == HTTPStatus.OK
    assert len(response.json()["assets"]) == 1


async def test_batch_get_empty_ids_422(api_client: AsyncClient, user_headers: dict[str, str]) -> None:
    response = await api_client.post(
        f"{API_PREFIX}/assets/batch",
        headers=user_headers,
        json={"assetIds": []},
    )
    assert response.status_code == HTTPStatus.UNPROCESSABLE_ENTITY


async def test_batch_get_too_many_ids_422(api_client: AsyncClient, user_headers: dict[str, str]) -> None:
    ids = [str(uuid4()) for _ in range(101)]
    response = await api_client.post(
        f"{API_PREFIX}/assets/batch",
        headers=user_headers,
        json={"assetIds": ids},
    )
    assert response.status_code == HTTPStatus.UNPROCESSABLE_ENTITY


async def test_batch_get_foreign_asset_unavailable(
    api_client: AsyncClient,
    user_headers: dict[str, str],
    database: async_sessionmaker[AsyncSession],
    namespace: str,
) -> None:
    foreign_auth = build_auth_user(email="foreign-batch@example.com")
    scope = build_asset_scope(organization_id=foreign_auth.user.organization_id, namespace=namespace)
    foreign_asset = build_asset(scope=scope, created_by=foreign_auth.id)
    await persist_asset(database, foreign_asset)

    response = await api_client.post(
        f"{API_PREFIX}/assets/batch",
        headers=user_headers,
        json={"assetIds": [str(foreign_asset.id)]},
    )
    assert response.status_code == HTTPStatus.OK
    assert response.json()["assets"] == []
    assert response.json()["unavailableAssetIds"] == [str(foreign_asset.id)]