import asyncio
from http import HTTPStatus
from uuid import uuid4

import pytest
from httpx import AsyncClient
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from src.application.uploads.config import MiB
from tests.integration.helpers import count_rows, create_upload_body, fetch_outbox_types, put_to_presigned, uploads_url

pytestmark = [pytest.mark.integration, pytest.mark.concurrency]

SINGLE_UPLOAD_BYTES = 4 * MiB
PAYLOAD = b"race-complete"


async def _open_single_upload(api_client: AsyncClient, headers: dict[str, str], upload_id) -> None:
    prepare = await api_client.put(
        uploads_url(upload_id),
        headers=headers,
        json=create_upload_body(filename="race.bin", size_bytes=len(PAYLOAD)),
    )
    prepare.raise_for_status()
    grant = prepare.json()["grant"]
    await put_to_presigned(grant["url"], PAYLOAD, grant["headers"]["Content-Type"])


async def test_concurrent_complete_single_outbox_event(
    api_client: AsyncClient,
    user_headers: dict[str, str],
    database: async_sessionmaker[AsyncSession],
) -> None:
    upload_id = uuid4()
    await _open_single_upload(api_client, user_headers, upload_id)

    async def complete_once() -> int:
        response = await api_client.post(
            f"{uploads_url(upload_id)}/complete",
            headers=user_headers,
            json={"parts": []},
        )
        return response.status_code

    statuses = await asyncio.gather(complete_once(), complete_once())
    assert all(code in {HTTPStatus.OK, HTTPStatus.CONFLICT} for code in statuses)
    assert HTTPStatus.OK in statuses

    async with database() as session:
        assert await count_rows(session, "upload_sessions") == 1
        result = await session.execute(text("SELECT status FROM upload_sessions WHERE id = :id"), {"id": upload_id})
        assert result.scalar_one() == "finalizing"

    outbox = await fetch_outbox_types(database)
    assert outbox.count("upload.completion_requested") == 1


async def test_concurrent_create_same_upload_id(
    api_client: AsyncClient,
    user_headers: dict[str, str],
    database: async_sessionmaker[AsyncSession],
) -> None:
    upload_id = uuid4()
    payload = create_upload_body(filename="race-create.bin", size_bytes=SINGLE_UPLOAD_BYTES)

    async def create_once() -> int:
        response = await api_client.put(uploads_url(upload_id), headers=user_headers, json=payload)
        return response.status_code

    statuses = await asyncio.gather(create_once(), create_once())
    assert statuses.count(HTTPStatus.CREATED) == 1
    assert all(
        status in {HTTPStatus.OK, HTTPStatus.CREATED, HTTPStatus.CONFLICT} for status in statuses
    )

    async with database() as session:
        assert await count_rows(session, "upload_sessions") == 1
        assert await count_rows(session, "assets") == 1