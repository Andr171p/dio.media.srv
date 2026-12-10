"""E2E smoke: multipart upload against a running Media service."""

from http import HTTPStatus
from os import getenv
from uuid import uuid4

import httpx
import pytest

from src.application.uploads.config import MiB

pytestmark = [pytest.mark.e2e, pytest.mark.slow]

BASE_URL = getenv("MEDIA_E2E_BASE_URL")
TOKEN = getenv("MEDIA_E2E_TOKEN")
NAMESPACE = getenv("MEDIA_E2E_NAMESPACE", "e2e")
PART_SIZE = 5 * MiB
FILE_SIZE = PART_SIZE + 1024


def _configured() -> bool:
    return bool(BASE_URL and TOKEN)


@pytest.mark.skipif(not _configured(), reason="MEDIA_E2E_BASE_URL and MEDIA_E2E_TOKEN are required")
@pytest.mark.asyncio
async def test_multipart_upload_smoke() -> None:
    upload_id = uuid4()
    payload = b"a" * FILE_SIZE
    headers = {
        "Authorization": f"Bearer {TOKEN}",
        "X-Media-Namespace": NAMESPACE,
        "Content-Type": "application/json",
    }

    async with httpx.AsyncClient(base_url=BASE_URL, timeout=60.0) as client:
        create = await client.put(
            f"/api/user/v1/uploads/{upload_id}",
            headers=headers,
            json={
                "filename": "e2e-multipart.bin",
                "sizeBytes": FILE_SIZE,
                "contentType": "application/octet-stream",
            },
        )
        assert create.status_code == HTTPStatus.CREATED
        assert create.json()["upload"]["mode"] == "multipart"

        sign = await client.post(
            f"/api/user/v1/uploads/{upload_id}/parts/sign",
            headers=headers,
            json={"partNumbers": [1, 2]},
        )
        assert sign.status_code == HTTPStatus.OK
        grants = sign.json()
        assert len(grants) == 2

        parts: list[dict[str, object]] = []
        offsets = (0, PART_SIZE)
        for grant, offset in zip(grants, offsets, strict=True):
            chunk = payload[offset : offset + PART_SIZE]
            put = await client.put(grant["url"], content=chunk)
            assert put.status_code in {HTTPStatus.OK, HTTPStatus.NO_CONTENT}
            etag = put.headers["etag"].strip('"')
            parts.append({"partNumber": grant["partNumber"], "etag": etag})

        complete = await client.post(
            f"/api/user/v1/uploads/{upload_id}/complete",
            headers=headers,
            json={"parts": parts},
        )
        assert complete.status_code == HTTPStatus.OK
        assert complete.json()["status"] == "finalizing"
