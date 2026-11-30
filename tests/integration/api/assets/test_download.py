from http import HTTPStatus
from uuid import uuid4

from httpx import AsyncClient

from tests.integration.helpers import assets_url, response_error_code


async def test_download_ready_asset(
    api_client: AsyncClient,
    user_headers: dict[str, str],
    seed_ready_asset,
) -> None:
    response = await api_client.post(
        f"{assets_url(seed_ready_asset.id)}/download",
        headers=user_headers,
        json={},
    )
    assert response.status_code == HTTPStatus.OK
    body = response.json()
    assert body["url"]
    assert body["expiresAt"]


async def test_download_pending_asset_conflict(
    api_client: AsyncClient,
    user_headers: dict[str, str],
    seed_pending_asset,
) -> None:
    response = await api_client.post(
        f"{assets_url(seed_pending_asset.id)}/download",
        headers=user_headers,
        json={},
    )
    assert response.status_code == HTTPStatus.CONFLICT
    assert response_error_code(response.json()) == "asset_not_ready"


async def test_download_quarantined_asset_conflict(
    api_client: AsyncClient,
    user_headers: dict[str, str],
    seed_quarantined_asset,
) -> None:
    response = await api_client.post(
        f"{assets_url(seed_quarantined_asset.id)}/download",
        headers=user_headers,
        json={},
    )
    assert response.status_code == HTTPStatus.CONFLICT
    assert response_error_code(response.json()) == "asset_not_ready"
