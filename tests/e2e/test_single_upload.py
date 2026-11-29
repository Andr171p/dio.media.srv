"""E2E smoke: single upload against a running Media service.

Requires a deployed/local stack (``BASE_URL``, ``TOKEN``, namespace).
Skipped by default when env is not configured.
"""

from http import HTTPStatus
from os import getenv
from uuid import uuid4

import httpx
import pytest

pytestmark = [pytest.mark.e2e, pytest.mark.slow]

BASE_URL = getenv("MEDIA_E2E_BASE_URL")
TOKEN = getenv("MEDIA_E2E_TOKEN")
NAMESPACE = getenv("MEDIA_E2E_NAMESPACE", "e2e")
SINGLE_PAYLOAD = b"dios-media-e2e-single-upload"


def _configured() -> bool:
    return bool(BASE_URL and TOKEN)


@pytest.mark.skipif(not _configured(), reason="MEDIA_E2E_BASE_URL and MEDIA_E2E_TOKEN are required")
@pytest.mark.asyncio
async def test_single_upload_smoke() -> None:
    upload_id = uuid4()
    headers = {
        "Authorization": f"Bearer {TOKEN}",
        "X-Media-Namespace": NAMESPACE,
        "Content-Type": "application/json",
    }

    async with httpx.AsyncClient(base_url=BASE_URL, timeout=30.0) as client:
        create = await client.put(
            f"/api/user/v1/uploads/{upload_id}",
            headers=headers,
            json={
                "filename": "e2e.bin",
                "sizeBytes": len(SINGLE_PAYLOAD),
                "contentType": "application/octet-stream",
            },
        )
        assert create.status_code == HTTPStatus.CREATED
        body = create.json()
        grant = body["grant"]
        assert grant is not None
        assert grant["type"] == "put"

        put = await client.put(
            grant["url"],
            content=SINGLE_PAYLOAD,
            headers={"Content-Type": "application/octet-stream"},
        )
        assert put.status_code in {HTTPStatus.OK, HTTPStatus.NO_CONTENT}

        complete = await client.post(
            f"/api/user/v1/uploads/{upload_id}/complete",
            headers=headers,
            json={"parts": []},
        )
        assert complete.status_code == HTTPStatus.OK
        assert complete.json()["status"] == "finalizing"
