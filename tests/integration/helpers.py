from __future__ import annotations

from http import HTTPStatus
from uuid import UUID, uuid4

import httpx
from httpx import AsyncClient
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from tests.fixtures.application import API_PREFIX


def uploads_url(upload_id: UUID) -> str:
    return f"{API_PREFIX}/uploads/{upload_id}"


def assets_url(asset_id: UUID) -> str:
    return f"{API_PREFIX}/assets/{asset_id}"


def processing_jobs_url(asset_id: UUID) -> str:
    return f"{API_PREFIX}/assets/{asset_id}/processing-jobs"


async def put_to_presigned(
    url: str,
    content: bytes,
    content_type: str | None = "application/octet-stream",
    *,
    extra_headers: dict[str, str] | None = None,
) -> str:
    """PUT bytes to a presigned S3 URL (uses a real HTTP client, not the ASGI test client)."""
    headers: dict[str, str] = {}
    if content_type is not None:
        headers["Content-Type"] = content_type
    if extra_headers:
        headers.update(extra_headers)

    timeout = httpx.Timeout(120.0, connect=30.0)
    async with httpx.AsyncClient(timeout=timeout) as client:
        response = await client.put(url, content=content, headers=headers)
    response.raise_for_status()
    etag = response.headers.get("etag", "")
    return etag.strip('"')


def response_error_code(payload: dict[str, object]) -> str:
    if "error_code" in payload:
        return str(payload["error_code"])
    return str(payload["errorCode"])


async def count_rows(session: AsyncSession, table: str) -> int:
    result = await session.execute(text(f"SELECT COUNT(*) FROM {table}"))
    return int(result.scalar_one())


async def fetch_outbox_types(sessionmaker: async_sessionmaker[AsyncSession]) -> list[str]:
    async with sessionmaker() as session:
        result = await session.execute(text("SELECT type_ FROM outbox_messages ORDER BY occurred_on, id"))
        return list(result.scalars().all())


def create_upload_body(
    *,
    filename: str = "sample.bin",
    size_bytes: int,
    content_type: str = "application/octet-stream",
) -> dict[str, object]:
    return {
        "filename": filename,
        "sizeBytes": size_bytes,
        "contentType": content_type,
    }


async def prepare_put_complete(
    api_client: AsyncClient,
    headers: dict[str, str],
    *,
    content: bytes,
    filename: str = "upload.bin",
) -> tuple[UUID, UUID]:
    """Prepare → PUT object → complete. Returns (upload_id, asset_id)."""
    upload_id = uuid4()
    prepare = await api_client.put(
        uploads_url(upload_id),
        headers=headers,
        json=create_upload_body(filename=filename, size_bytes=len(content)),
    )
    assert prepare.status_code == HTTPStatus.CREATED
    grant = prepare.json()["grant"]
    await put_to_presigned(grant["url"], content, grant["headers"]["Content-Type"])

    complete = await api_client.post(
        f"{uploads_url(upload_id)}/complete",
        headers=headers,
        json={"parts": []},
    )
    assert complete.status_code == HTTPStatus.OK
    return upload_id, UUID(str(complete.json()["assetId"]))


async def count_pending_outbox(sessionmaker: async_sessionmaker[AsyncSession]) -> int:
    async with sessionmaker() as session:
        result = await session.execute(
            text("SELECT COUNT(*) FROM outbox_messages WHERE processed_at IS NULL AND failed_at IS NULL"),
        )
        return int(result.scalar_one())


async def requeue_outbox_type(
    sessionmaker: async_sessionmaker[AsyncSession],
    event_type: str,
) -> int:
    """Marks processed rows of ``event_type`` pending again (simulates lost ack)."""
    async with sessionmaker() as session:
        result = await session.execute(
            text(
                "UPDATE outbox_messages "
                "SET processed_at = NULL, failed_at = NULL, last_error = NULL, "
                "available_at = now() "
                "WHERE type_ = :event_type AND processed_at IS NOT NULL"
            ),
            {"event_type": event_type},
        )
        await session.commit()
        return int(result.rowcount or 0)
