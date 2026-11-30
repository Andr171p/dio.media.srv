from http import HTTPStatus
from uuid import uuid4

import pytest
from httpx import AsyncClient
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from src.application.uploads.config import MiB
from tests.integration.helpers import count_rows, create_upload_body, response_error_code, uploads_url

MAX_UPLOAD_BYTES = 100 * MiB
MULTIPART_THRESHOLD_BYTES = 5 * MiB
SINGLE_UPLOAD_BYTES = MULTIPART_THRESHOLD_BYTES - 1


@pytest.mark.parametrize(
    ("size_bytes", "expected_mode"),
    [
        (SINGLE_UPLOAD_BYTES, "single"),
        (MULTIPART_THRESHOLD_BYTES, "multipart"),
        (10 * MiB, "multipart"),
    ],
    ids=["single", "multipart-at-threshold", "multipart-10mib"],
)
async def test_create_upload_modes(
    api_client: AsyncClient,
    user_headers: dict[str, str],
    size_bytes: int,
    expected_mode: str,
) -> None:
    upload_id = uuid4()
    response = await api_client.put(
        uploads_url(upload_id),
        headers=user_headers,
        json=create_upload_body(filename="modes.bin", size_bytes=size_bytes),
    )

    assert response.status_code == HTTPStatus.CREATED
    body = response.json()
    assert body["upload"]["mode"] == expected_mode
    assert body["upload"]["status"] == "open"
    assert body["grant"] is not None


async def test_create_idempotent_same_spec_returns_200(
    api_client: AsyncClient,
    user_headers: dict[str, str],
    database: async_sessionmaker[AsyncSession],
) -> None:
    upload_id = uuid4()
    payload = create_upload_body(filename="same.bin", size_bytes=SINGLE_UPLOAD_BYTES)

    first = await api_client.put(uploads_url(upload_id), headers=user_headers, json=payload)
    second = await api_client.put(uploads_url(upload_id), headers=user_headers, json=payload)

    assert first.status_code == HTTPStatus.CREATED
    assert second.status_code == HTTPStatus.OK
    assert first.json()["upload"]["assetId"] == second.json()["upload"]["assetId"]

    async with database() as session:
        assert await count_rows(session, "upload_sessions") == 1
        assert await count_rows(session, "assets") == 1


async def test_create_conflict_different_spec(
    api_client: AsyncClient,
    user_headers: dict[str, str],
) -> None:
    upload_id = uuid4()
    await api_client.put(
        uploads_url(upload_id),
        headers=user_headers,
        json=create_upload_body(filename="a.bin", size_bytes=SINGLE_UPLOAD_BYTES),
    )

    response = await api_client.put(
        uploads_url(upload_id),
        headers=user_headers,
        json=create_upload_body(filename="b.bin", size_bytes=SINGLE_UPLOAD_BYTES),
    )

    assert response.status_code == HTTPStatus.CONFLICT
    assert response_error_code(response.json()) == "upload_conflict"


async def test_create_file_too_large(
    api_client: AsyncClient,
    user_headers: dict[str, str],
) -> None:
    upload_id = uuid4()
    response = await api_client.put(
        uploads_url(upload_id),
        headers=user_headers,
        json=create_upload_body(filename="huge.bin", size_bytes=MAX_UPLOAD_BYTES + 1),
    )

    assert response.status_code == HTTPStatus.REQUEST_ENTITY_TOO_LARGE
    assert response_error_code(response.json()) == "file_too_large"


async def test_create_missing_namespace(
    api_client: AsyncClient,
    user_auth,
    auth_headers_factory,
) -> None:
    upload_id = uuid4()
    headers = auth_headers_factory(user_auth)
    del headers["X-Media-Namespace"]

    response = await api_client.put(
        uploads_url(upload_id),
        headers=headers,
        json=create_upload_body(filename="nons.bin", size_bytes=1024),
    )

    assert response.status_code == HTTPStatus.UNPROCESSABLE_ENTITY
    assert response_error_code(response.json()) == "validation_error"


async def test_create_invalid_namespace_pattern(
    api_client: AsyncClient,
    user_auth,
    auth_headers_factory,
) -> None:
    upload_id = uuid4()
    headers = auth_headers_factory(user_auth, media_namespace="Bad-Namespace")

    response = await api_client.put(
        uploads_url(upload_id),
        headers=headers,
        json=create_upload_body(filename="nons.bin", size_bytes=1024),
    )

    assert response.status_code == HTTPStatus.UNPROCESSABLE_ENTITY
    assert response_error_code(response.json()) == "validation_error"


async def test_create_persists_single_session_row(
    api_client: AsyncClient,
    user_headers: dict[str, str],
    database: async_sessionmaker[AsyncSession],
) -> None:
    upload_id = uuid4()
    await api_client.put(
        uploads_url(upload_id),
        headers=user_headers,
        json=create_upload_body(filename="persist.bin", size_bytes=SINGLE_UPLOAD_BYTES),
    )

    async with database() as session:
        result = await session.execute(
            text("SELECT mode FROM upload_sessions WHERE id = :id"),
            {"id": upload_id},
        )
        assert result.scalar_one() == "single"
