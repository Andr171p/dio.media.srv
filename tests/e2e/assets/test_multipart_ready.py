"""Multipart upload E2E through outbox relay → ingestion → READY."""

from __future__ import annotations

from http import HTTPStatus
from uuid import uuid4

import httpx
import pytest

from src.application.uploads.config import MiB
from src.domain.assets.types import AssetStatus
from tests.e2e.helpers import wait_asset_status

pytestmark = [pytest.mark.e2e, pytest.mark.slow]

PART_SIZE = 5 * MiB
TOTAL_SIZE = 5 * MiB


@pytest.mark.asyncio
async def test_multipart_upload_reaches_ready(
    e2e_client: httpx.AsyncClient,
    e2e_headers: dict[str, str],
) -> None:
    upload_id = uuid4()
    content = b"m" * TOTAL_SIZE

    prepare = await e2e_client.put(
        f"/api/user/v1/uploads/{upload_id}",
        headers=e2e_headers,
        json={
            "filename": "multi.bin",
            "sizeBytes": TOTAL_SIZE,
            "contentType": "application/octet-stream",
        },
    )
    assert prepare.status_code == HTTPStatus.CREATED, prepare.text
    body = prepare.json()
    assert body["upload"]["mode"] == "multipart"
    asset_id = body["upload"]["assetId"]

    sign = await e2e_client.post(
        f"/api/user/v1/uploads/{upload_id}/parts/sign",
        headers=e2e_headers,
        json={"partNumbers": [1]},
    )
    assert sign.status_code == HTTPStatus.OK, sign.text
    grant = sign.json()[0]
    put = await e2e_client.put(grant["url"], content=content)
    assert put.status_code in {HTTPStatus.OK, HTTPStatus.NO_CONTENT}, put.text
    etag = put.headers.get("etag", "").strip('"')

    complete = await e2e_client.post(
        f"/api/user/v1/uploads/{upload_id}/complete",
        headers=e2e_headers,
        json={"parts": [{"partNumber": 1, "etag": etag}]},
    )
    assert complete.status_code == HTTPStatus.OK, complete.text

    await wait_asset_status(
        e2e_client,
        e2e_headers,
        asset_id,
        expected=AssetStatus.READY.value,
        timeout=180.0,
    )

    download = await e2e_client.post(
        f"/api/user/v1/assets/{asset_id}/download",
        headers=e2e_headers,
        json={},
    )
    assert download.status_code == HTTPStatus.OK, download.text
    fetched = await e2e_client.get(download.json()["url"])
    assert fetched.content == content
