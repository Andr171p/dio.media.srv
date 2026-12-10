"""P0: cross-organization isolation for jobs."""

from __future__ import annotations

from http import HTTPStatus
from uuid import UUID, uuid4

import httpx
import pytest

from tests.e2e.audio import build_pcm_wav
from tests.support.clients.media import MediaClient

pytestmark = [pytest.mark.e2e, pytest.mark.slow]

FOREIGN_ORG = UUID("11111111-1111-1111-1111-111111111111")
FOREIGN_USER = UUID("33333333-3333-3333-3333-333333333333")


@pytest.mark.asyncio
async def test_foreign_organization_cannot_read_job(
    media_client: MediaClient,
    e2e_client: httpx.AsyncClient,
    e2e_headers: dict[str, str],
) -> None:
    asset = await media_client.upload_asset(build_pcm_wav(duration_ms=300), filename="iso.wav")
    await media_client.wait_for_asset_ready(asset["id"])
    job = await media_client.create_processing_job(
        asset["id"],
        params={"profile": "fast", "language": "ru"},
    )

    foreign_headers = {
        **e2e_headers,
        "X-E2E-Organization-Id": str(FOREIGN_ORG),
        "X-E2E-User-Id": str(FOREIGN_USER),
    }
    response = await e2e_client.get(
        f"/api/user/v1/assets/{asset['id']}/processing-jobs/{job['id']}",
        headers=foreign_headers,
    )
    assert response.status_code in {HTTPStatus.NOT_FOUND, HTTPStatus.FORBIDDEN, HTTPStatus.UNAUTHORIZED}
