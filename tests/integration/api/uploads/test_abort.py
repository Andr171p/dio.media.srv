from http import HTTPStatus
from uuid import uuid4

from httpx import AsyncClient
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from src.application.uploads.config import MiB
from src.domain.assets.types import AssetStatus
from tests.integration.helpers import create_upload_body, fetch_outbox_types, uploads_url

SINGLE_UPLOAD_BYTES = 4 * MiB


async def test_abort_open_upload(
    api_client: AsyncClient,
    user_headers: dict[str, str],
    database: async_sessionmaker[AsyncSession],
) -> None:
    upload_id = uuid4()
    prepare = await api_client.put(
        uploads_url(upload_id),
        headers=user_headers,
        json=create_upload_body(filename="abort-me.bin", size_bytes=SINGLE_UPLOAD_BYTES),
    )
    asset_id = prepare.json()["upload"]["assetId"]

    response = await api_client.post(f"{uploads_url(upload_id)}/abort", headers=user_headers)
    assert response.status_code == HTTPStatus.ACCEPTED

    async with database() as session:
        asset_status = await session.execute(
            text("SELECT status FROM assets WHERE id = :id"),
            {"id": asset_id},
        )
        assert asset_status.scalar_one() == AssetStatus.DELETING.value

    outbox_types = await fetch_outbox_types(database)
    assert "asset.deletion_requested" in outbox_types
