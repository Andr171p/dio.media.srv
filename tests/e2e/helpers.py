from __future__ import annotations

import asyncio
from http import HTTPStatus
from uuid import UUID, uuid4

import httpx
from sqlalchemy import text

from tests.e2e.harness.env import apply_e2e_env


async def prepare_put_complete(
    client: httpx.AsyncClient,
    headers: dict[str, str],
    *,
    content: bytes,
    filename: str = "e2e.bin",
) -> tuple[UUID, UUID]:
    upload_id = uuid4()
    prepare = await client.put(
        f"/api/user/v1/uploads/{upload_id}",
        headers=headers,
        json={
            "filename": filename,
            "sizeBytes": len(content),
            "contentType": "application/octet-stream",
        },
    )
    assert prepare.status_code == HTTPStatus.CREATED, prepare.text
    grant = prepare.json()["grant"]
    put = await client.put(
        grant["url"],
        content=content,
        headers={"Content-Type": grant["headers"]["Content-Type"]},
    )
    assert put.status_code in {HTTPStatus.OK, HTTPStatus.NO_CONTENT}, put.text

    complete = await client.post(
        f"/api/user/v1/uploads/{upload_id}/complete",
        headers=headers,
        json={"parts": []},
    )
    assert complete.status_code == HTTPStatus.OK, complete.text
    return upload_id, UUID(str(complete.json()["assetId"]))


async def wait_asset_status(
    client: httpx.AsyncClient,
    headers: dict[str, str],
    asset_id: UUID,
    *,
    expected: str,
    timeout: float = 90.0,
) -> dict:
    loop = asyncio.get_running_loop()
    deadline = loop.time() + timeout
    last: dict | None = None
    while loop.time() < deadline:
        response = await client.get(f"/api/user/v1/assets/{asset_id}", headers=headers)
        assert response.status_code == HTTPStatus.OK, response.text
        last = response.json()
        if last["status"] == expected:
            return last
        await asyncio.sleep(0.4)
    raise AssertionError(f"asset {asset_id} did not reach {expected!r}; last={last}")


async def workspace_object_count(job_id: UUID) -> int:
    """Количество версий объектов под ``processing/{job_id}/`` (workspace должен быть очищен после job)."""
    apply_e2e_env()
    from ddf.infra.s3 import S3Client, S3Config

    from src.application.processing.workspace import processing_workspace_prefix

    storage = S3Client(S3Config())  # type: ignore[call-arg]
    count = 0
    async for _item in storage.list_object_versions(prefix=processing_workspace_prefix(job_id)):
        count += 1
    return count


async def inference_calls(job_id: UUID) -> list[dict]:
    """Строки ``inference_calls`` задачи: шаг, провайдер, статус, причина завершения и сохранённый usage."""
    apply_e2e_env()
    from ddf.infra.database.sqlalchemy import PostgresConfig

    from src.infra.database.connection import create_database

    engine, sessionmaker = create_database(PostgresConfig())
    try:
        async with sessionmaker() as session:
            rows = await session.execute(
                text(
                    "SELECT step, attempt, provider, model, status, failure_code, finished_at, usage "
                    "FROM inference_calls "
                    "WHERE job_id = :job_id ORDER BY step, attempt"
                ),
                {"job_id": job_id},
            )
            return [dict(row) for row in rows.mappings()]
    finally:
        await engine.dispose()


async def force_cleanup_due(asset_id: UUID) -> None:
    """Makes deletion cleanup immediately due against real Temporal (wall clock)."""
    apply_e2e_env()
    from ddf.infra.database.sqlalchemy import PostgresConfig

    from src.infra.database.connection import create_database

    engine, sessionmaker = create_database(PostgresConfig())
    try:
        async with sessionmaker() as session:
            await session.execute(
                text("UPDATE upload_sessions SET expires_at = now() - interval '1 hour' WHERE asset_id = :asset_id"),
                {"asset_id": asset_id},
            )
            await session.commit()
    finally:
        await engine.dispose()
