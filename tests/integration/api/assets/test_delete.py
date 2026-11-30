from http import HTTPStatus

from httpx import AsyncClient
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from src.domain.assets.types import AssetStatus
from tests.integration.helpers import assets_url, fetch_outbox_types, response_error_code


async def test_delete_ready_asset(
    api_client: AsyncClient,
    user_headers: dict[str, str],
    seed_ready_asset,
    database: async_sessionmaker[AsyncSession],
) -> None:
    response = await api_client.delete(assets_url(seed_ready_asset.id), headers=user_headers)
    assert response.status_code == HTTPStatus.ACCEPTED

    async with database() as session:
        status = await session.execute(
            text("SELECT status FROM assets WHERE id = :id"),
            {"id": seed_ready_asset.id},
        )
        assert status.scalar_one() == AssetStatus.DELETING.value

    assert "asset.deletion_requested" in await fetch_outbox_types(database)


async def test_delete_pending_asset_conflict(
    api_client: AsyncClient,
    user_headers: dict[str, str],
    seed_pending_asset,
) -> None:
    response = await api_client.delete(assets_url(seed_pending_asset.id), headers=user_headers)
    assert response.status_code == HTTPStatus.CONFLICT
    assert response_error_code(response.json()) == "asset_upload_in_progress"


async def test_delete_idempotent(
    api_client: AsyncClient,
    user_headers: dict[str, str],
    seed_ready_asset,
) -> None:
    first = await api_client.delete(assets_url(seed_ready_asset.id), headers=user_headers)
    second = await api_client.delete(assets_url(seed_ready_asset.id), headers=user_headers)
    assert first.status_code == HTTPStatus.ACCEPTED
    assert second.status_code == HTTPStatus.ACCEPTED
