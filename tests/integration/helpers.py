from __future__ import annotations

from uuid import UUID

import httpx
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from tests.fixtures.application import API_PREFIX


def uploads_url(upload_id: UUID) -> str:
    return f"{API_PREFIX}/uploads/{upload_id}"


def assets_url(asset_id: UUID) -> str:
    return f"{API_PREFIX}/assets/{asset_id}"


async def put_to_presigned(
    url: str,
    content: bytes,
    content_type: str | None = "application/octet-stream",
    *,
    extra_headers: dict[str, str] | None = None,
) -> str:
    """PUT bytes to a presigned S3/MinIO URL (uses a real HTTP client, not the ASGI test client)."""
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
    return str(payload["error_code"])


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