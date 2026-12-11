from __future__ import annotations

from http import HTTPStatus

import pytest
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from tests.integration.api.processing.conftest import API_TEST_OPERATION
from tests.integration.helpers import count_rows, fetch_outbox_types, processing_jobs_url

pytestmark = pytest.mark.integration


async def test_create_processing_job_accepted_and_persisted(
    api_client: AsyncClient,
    user_headers: dict[str, str],
    seed_ready_asset,
    database: async_sessionmaker[AsyncSession],
) -> None:
    response = await api_client.post(
        processing_jobs_url(seed_ready_asset.id),
        headers=user_headers,
        json={"operation": API_TEST_OPERATION, "params": {"tag": "integration"}},
    )

    assert response.status_code == HTTPStatus.ACCEPTED
    body = response.json()
    assert body["status"] == "pending"
    assert body["operation"] == API_TEST_OPERATION
    assert body["assetId"] == str(seed_ready_asset.id)

    async with database() as session:
        assert await count_rows(session, "processing_jobs") == 1

    outbox = await fetch_outbox_types(database)
    assert outbox.count("media.processing.job.created") == 1
