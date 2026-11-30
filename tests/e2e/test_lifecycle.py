"""Full Media Core E2E against compose infra + managed API/workers/outbox relay."""

from __future__ import annotations

from http import HTTPStatus
from uuid import UUID

import httpx
import pytest

from src.domain.assets.types import AssetStatus
from tests.e2e.harness.workers import EICAR_MARKER
from tests.e2e.helpers import force_cleanup_due, prepare_put_complete, wait_asset_status

pytestmark = [pytest.mark.e2e, pytest.mark.slow]

CONTENT = b"dios-media-e2e-lifecycle-payload"
EICAR = (
    b"X5O!P%@AP[4\\PZX54(P^)7CC)7}$" + EICAR_MARKER + b"!$H+H*"
)


@pytest.mark.asyncio
async def test_single_upload_ready_download_delete(
    e2e_client: httpx.AsyncClient,
    e2e_headers: dict[str, str],
) -> None:
    upload_id, asset_id = await prepare_put_complete(
        e2e_client,
        e2e_headers,
        content=CONTENT,
        filename="lifecycle.bin",
    )
    assert isinstance(upload_id, UUID)

    asset = await wait_asset_status(
        e2e_client,
        e2e_headers,
        asset_id,
        expected=AssetStatus.READY.value,
    )
    assert asset["status"] == AssetStatus.READY.value

    download = await e2e_client.post(
        f"/api/user/v1/assets/{asset_id}/download",
        headers=e2e_headers,
        json={},
    )
    assert download.status_code == HTTPStatus.OK, download.text
    fetched = await e2e_client.get(download.json()["url"])
    assert fetched.status_code == HTTPStatus.OK
    assert fetched.content == CONTENT

    deleted = await e2e_client.delete(f"/api/user/v1/assets/{asset_id}", headers=e2e_headers)
    assert deleted.status_code == HTTPStatus.ACCEPTED, deleted.text

    await force_cleanup_due(asset_id)
    await wait_asset_status(
        e2e_client,
        e2e_headers,
        asset_id,
        expected=AssetStatus.DELETED.value,
        timeout=120.0,
    )

    blocked = await e2e_client.post(
        f"/api/user/v1/assets/{asset_id}/download",
        headers=e2e_headers,
        json={},
    )
    assert blocked.status_code == HTTPStatus.CONFLICT


@pytest.mark.asyncio
async def test_infected_upload_is_rejected(
    e2e_client: httpx.AsyncClient,
    e2e_headers: dict[str, str],
) -> None:
    _, asset_id = await prepare_put_complete(
        e2e_client,
        e2e_headers,
        content=EICAR,
        filename="eicar.bin",
    )

    asset = await wait_asset_status(
        e2e_client,
        e2e_headers,
        asset_id,
        expected=AssetStatus.REJECTED.value,
    )
    assert asset["status"] == AssetStatus.REJECTED.value

    download = await e2e_client.post(
        f"/api/user/v1/assets/{asset_id}/download",
        headers=e2e_headers,
        json={},
    )
    assert download.status_code == HTTPStatus.CONFLICT
