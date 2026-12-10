from __future__ import annotations

from http import HTTPStatus

import pytest
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from tests.integration.api.processing.conftest import API_TEST_OPERATION
from tests.integration.helpers import count_rows, processing_jobs_url, response_error_code

pytestmark = pytest.mark.integration


async def test_foreign_organization_create_forbidden_and_no_job_row(
    api_client: AsyncClient,
    seed_ready_asset,
    another_organization_auth,
    auth_headers_factory,
    bind_auth,
    database: async_sessionmaker[AsyncSession],
) -> None:
    bind_auth(another_organization_auth)
    headers = auth_headers_factory(another_organization_auth)

    response = await api_client.post(
        processing_jobs_url(seed_ready_asset.id),
        headers=headers,
        json={"operation": API_TEST_OPERATION, "params": {"tag": "forbidden"}},
    )

    # Cross-org access is masked as not-found (no resource existence leak).
    assert response.status_code == HTTPStatus.NOT_FOUND
    assert response_error_code(response.json()) == "not_found"

    async with database() as session:
        assert await count_rows(session, "processing_jobs") == 0
