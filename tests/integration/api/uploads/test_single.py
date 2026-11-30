from http import HTTPStatus
from uuid import uuid4

from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from src.application.uploads.config import MiB
from src.domain.uploads.types import UploadStatus
from tests.integration.helpers import create_upload_body, fetch_outbox_types, put_to_presigned, uploads_url

MULTIPART_THRESHOLD_BYTES = 5 * MiB
SINGLE_UPLOAD_BYTES = MULTIPART_THRESHOLD_BYTES - 1
SAMPLE_CONTENT = b"single-upload-bytes"


async def test_single_upload_flow_complete_finalizing_and_outbox(
    api_client: AsyncClient,
    user_headers: dict[str, str],
    database: async_sessionmaker[AsyncSession],
) -> None:
    upload_id = uuid4()
    prepare = await api_client.put(
        uploads_url(upload_id),
        headers=user_headers,
        json=create_upload_body(filename="single.bin", size_bytes=len(SAMPLE_CONTENT)),
    )
    assert prepare.status_code == HTTPStatus.CREATED

    grant = prepare.json()["grant"]
    assert grant["type"] == "put"

    await put_to_presigned(grant["url"], SAMPLE_CONTENT, grant["headers"]["Content-Type"])

    complete = await api_client.post(
        f"{uploads_url(upload_id)}/complete",
        headers=user_headers,
        json={"parts": []},
    )
    assert complete.status_code == HTTPStatus.OK
    assert complete.headers.get("Retry-After") == "2"
    assert complete.json()["status"] == UploadStatus.FINALIZING.value

    outbox_types = await fetch_outbox_types(database)
    assert outbox_types == ["upload.completion_requested"]
