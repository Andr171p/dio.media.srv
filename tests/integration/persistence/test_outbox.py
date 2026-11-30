from uuid import uuid4

from httpx import AsyncClient
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from tests.integration.helpers import create_upload_body, put_to_presigned, uploads_url

PAYLOAD = b"outbox-row"


async def test_complete_writes_outbox_row_with_type(
    api_client: AsyncClient,
    user_headers: dict[str, str],
    database: async_sessionmaker[AsyncSession],
) -> None:
    upload_id = uuid4()
    prepare = await api_client.put(
        uploads_url(upload_id),
        headers=user_headers,
        json=create_upload_body(filename="outbox.bin", size_bytes=len(PAYLOAD)),
    )
    grant = prepare.json()["grant"]
    await put_to_presigned(grant["url"], PAYLOAD, grant["headers"]["Content-Type"])

    await api_client.post(
        f"{uploads_url(upload_id)}/complete",
        headers=user_headers,
        json={"parts": []},
    )

    async with database() as session:
        rows = await session.execute(text("SELECT type_, payload FROM outbox_messages"))
        records = rows.all()
        assert len(records) == 1
        assert records[0][0] == "upload.completion_requested"
        assert records[0][1]["upload_id"] == str(upload_id)
