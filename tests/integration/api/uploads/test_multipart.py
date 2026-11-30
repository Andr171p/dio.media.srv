from http import HTTPStatus
from uuid import uuid4

import pytest
from httpx import AsyncClient

from src.application.uploads.config import MiB
from src.domain.uploads.types import UploadStatus
from tests.integration.helpers import create_upload_body, put_to_presigned, response_error_code, uploads_url

PART_SIZE_BYTES = 5 * MiB
MULTIPART_10_MIB = 10 * MiB
MULTIPART_5_MIB = 5 * MiB


async def _prepare_multipart(
    api_client: AsyncClient,
    headers: dict[str, str],
    upload_id,
    size_bytes: int,
) -> dict:
    response = await api_client.put(
        uploads_url(upload_id),
        headers=headers,
        json=create_upload_body(filename="multipart.bin", size_bytes=size_bytes),
    )
    response.raise_for_status()
    body = response.json()
    assert body["upload"]["mode"] == "multipart"
    assert body["grant"]["type"] == "multipart"
    assert body["grant"]["partSizeBytes"] == PART_SIZE_BYTES
    return body


async def _upload_parts(
    api_client: AsyncClient,
    headers: dict[str, str],
    upload_id,
    *,
    part_count: int,
    part_size: int,
    total_size: int,
) -> list[dict[str, object]]:
    payload = b"x" * part_size
    last_size = total_size - part_size * (part_count - 1)
    etags: list[dict[str, object]] = []

    for part_number in range(1, part_count + 1):
        sign = await api_client.post(
            f"{uploads_url(upload_id)}/parts/sign",
            headers=headers,
            json={"partNumbers": [part_number]},
        )
        sign.raise_for_status()
        grant = sign.json()[0]
        content = payload if part_number < part_count else b"x" * last_size
        etag = await put_to_presigned(grant["url"], content, content_type=None)
        etags.append({"partNumber": part_number, "etag": etag})

    return etags


@pytest.mark.parametrize(
    ("total_size", "part_count"),
    [(MULTIPART_10_MIB, 2), (MULTIPART_5_MIB, 1)],
    ids=["two-parts-10mib", "one-part-5mib"],
)
async def test_multipart_upload_complete_success(
    api_client: AsyncClient,
    user_headers: dict[str, str],
    total_size: int,
    part_count: int,
) -> None:
    upload_id = uuid4()
    await _prepare_multipart(api_client, user_headers, upload_id, total_size)
    parts = await _upload_parts(
        api_client,
        user_headers,
        upload_id,
        part_count=part_count,
        part_size=PART_SIZE_BYTES,
        total_size=total_size,
    )

    complete = await api_client.post(
        f"{uploads_url(upload_id)}/complete",
        headers=user_headers,
        json={"parts": parts},
    )
    assert complete.status_code == HTTPStatus.OK
    assert complete.headers.get("Retry-After") == "2"
    assert complete.json()["status"] == UploadStatus.FINALIZING.value


async def test_multipart_sign_invalid_part_numbers(
    api_client: AsyncClient,
    user_headers: dict[str, str],
) -> None:
    upload_id = uuid4()
    await _prepare_multipart(api_client, user_headers, upload_id, MULTIPART_10_MIB)

    response = await api_client.post(
        f"{uploads_url(upload_id)}/parts/sign",
        headers=user_headers,
        json={"partNumbers": [99]},
    )
    assert response.status_code == HTTPStatus.UNPROCESSABLE_ENTITY
    assert response_error_code(response.json()) == "invalid_upload_parts"


async def test_multipart_complete_empty_parts_422(
    api_client: AsyncClient,
    user_headers: dict[str, str],
) -> None:
    upload_id = uuid4()
    await _prepare_multipart(api_client, user_headers, upload_id, MULTIPART_10_MIB)

    response = await api_client.post(
        f"{uploads_url(upload_id)}/complete",
        headers=user_headers,
        json={"parts": []},
    )
    assert response.status_code == HTTPStatus.UNPROCESSABLE_ENTITY
    assert response_error_code(response.json()) == "invalid_upload_parts"


async def test_multipart_sign_batch(
    api_client: AsyncClient,
    user_headers: dict[str, str],
) -> None:
    upload_id = uuid4()
    await _prepare_multipart(api_client, user_headers, upload_id, MULTIPART_10_MIB)

    response = await api_client.post(
        f"{uploads_url(upload_id)}/parts/sign",
        headers=user_headers,
        json={"partNumbers": [1, 2]},
    )
    assert response.status_code == HTTPStatus.OK
    assert len(response.json()) == 2
