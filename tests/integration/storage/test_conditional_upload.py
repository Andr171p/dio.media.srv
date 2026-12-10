from __future__ import annotations

import pytest
from ddf.infra.s3 import S3Client

pytestmark = pytest.mark.integration


async def test_upload_if_absent_writes_once(s3_client: S3Client) -> None:
    key = "integration/conditional/object.bin"
    first_payload = b"first-bytes"
    second_payload = b"second-bytes"

    created = await s3_client.upload_if_absent(first_payload, key, "application/octet-stream")
    duplicate = await s3_client.upload_if_absent(second_payload, key, "application/octet-stream")

    assert created is True
    assert duplicate is False

    chunks: list[bytes] = []
    async for chunk in s3_client.download_stream(key):
        chunks.append(chunk)

    assert b"".join(chunks) == first_payload