from http import HTTPStatus
from uuid import uuid4

import pytest
from ddf.infra.outbox.sqlalchemy import SqlAlchemyOutboxStore
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from src.application.uploads.config import MiB
from src.domain.uploads.types import UploadStatus
from tests.integration.helpers import (
    count_rows,
    create_upload_body,
    fetch_outbox_types,
    put_to_presigned,
    response_error_code,
    uploads_url,
)

SINGLE_UPLOAD_BYTES = 4 * MiB
SAMPLE = b"complete-flow"


async def _prepare_and_put_single(api_client: AsyncClient, headers: dict[str, str], upload_id) -> None:
    prepare = await api_client.put(
        uploads_url(upload_id),
        headers=headers,
        json=create_upload_body(filename="complete.bin", size_bytes=len(SAMPLE)),
    )
    prepare.raise_for_status()
    grant = prepare.json()["grant"]
    await put_to_presigned(grant["url"], SAMPLE, grant["headers"]["Content-Type"])


async def test_complete_first_request(
    api_client: AsyncClient,
    user_headers: dict[str, str],
) -> None:
    upload_id = uuid4()
    await _prepare_and_put_single(api_client, user_headers, upload_id)

    response = await api_client.post(
        f"{uploads_url(upload_id)}/complete",
        headers=user_headers,
        json={"parts": []},
    )
    assert response.status_code == HTTPStatus.OK
    assert response.json()["status"] == UploadStatus.FINALIZING.value


async def test_complete_idempotent(
    api_client: AsyncClient,
    user_headers: dict[str, str],
    database: async_sessionmaker[AsyncSession],
) -> None:
    upload_id = uuid4()
    await _prepare_and_put_single(api_client, user_headers, upload_id)

    first = await api_client.post(
        f"{uploads_url(upload_id)}/complete",
        headers=user_headers,
        json={"parts": []},
    )
    second = await api_client.post(
        f"{uploads_url(upload_id)}/complete",
        headers=user_headers,
        json={"parts": []},
    )
    assert first.status_code == HTTPStatus.OK
    assert second.status_code == HTTPStatus.OK

    outbox_types = await fetch_outbox_types(database)
    assert outbox_types.count("upload.completion_requested") == 1


async def test_complete_conflicting_parts(
    api_client: AsyncClient,
    user_headers: dict[str, str],
) -> None:
    upload_id = uuid4()
    await _prepare_and_put_single(api_client, user_headers, upload_id)

    await api_client.post(
        f"{uploads_url(upload_id)}/complete",
        headers=user_headers,
        json={"parts": []},
    )
    response = await api_client.post(
        f"{uploads_url(upload_id)}/complete",
        headers=user_headers,
        json={"parts": [{"partNumber": 1, "etag": "deadbeef"}]},
    )
    assert response.status_code == HTTPStatus.CONFLICT
    assert response_error_code(response.json()) == "upload_completion_conflict"


async def test_complete_after_abort(
    api_client: AsyncClient,
    user_headers: dict[str, str],
) -> None:
    upload_id = uuid4()
    await api_client.put(
        uploads_url(upload_id),
        headers=user_headers,
        json=create_upload_body(filename="abort-then-complete.bin", size_bytes=SINGLE_UPLOAD_BYTES),
    )

    abort = await api_client.post(f"{uploads_url(upload_id)}/abort", headers=user_headers)
    assert abort.status_code == HTTPStatus.ACCEPTED

    complete = await api_client.post(
        f"{uploads_url(upload_id)}/complete",
        headers=user_headers,
        json={"parts": []},
    )
    assert complete.status_code in {HTTPStatus.CONFLICT, HTTPStatus.UNPROCESSABLE_ENTITY}


async def test_complete_outbox_atomicity_on_failure(
    api_client: AsyncClient,
    user_headers: dict[str, str],
    database: async_sessionmaker[AsyncSession],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    upload_id = uuid4()
    await _prepare_and_put_single(api_client, user_headers, upload_id)

    async def failing_save_all(self, *args, **kwargs):  # noqa: ANN001, ARG001
        raise RuntimeError("simulated outbox failure")

    monkeypatch.setattr(SqlAlchemyOutboxStore, "save_all", failing_save_all)

    response = await api_client.post(
        f"{uploads_url(upload_id)}/complete",
        headers=user_headers,
        json={"parts": []},
    )
    assert response.status_code == HTTPStatus.INTERNAL_SERVER_ERROR

    async with database() as session:
        assert await count_rows(session, "outbox_messages") == 0

    state = await api_client.get(uploads_url(upload_id), headers=user_headers)
    assert state.json()["status"] == UploadStatus.OPEN.value