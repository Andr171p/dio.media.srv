from http import HTTPStatus
from uuid import uuid4

import httpx
import pytest
from ddf.infra.s3 import S3Client
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from temporalio.testing import WorkflowEnvironment

from src.application.uploads.config import MiB
from src.domain.assets.types import AssetStatus
from tests.integration.helpers import (
    assets_url,
    create_upload_body,
    put_to_presigned,
    uploads_url,
)
from tests.integration.pipeline.harness import (
    await_ingestion,
    drain_outbox,
    media_execution_plane,
    run_deletion,
)
from tests.support.fakes.security import FakeMalwareScanner

pytestmark = [pytest.mark.integration, pytest.mark.e2e, pytest.mark.slow]

PART_SIZE = 5 * MiB
TOTAL_SIZE = 5 * MiB


@pytest.mark.asyncio
async def test_multipart_upload_reaches_ready(
    api_client: AsyncClient,
    user_headers: dict[str, str],
    database: async_sessionmaker[AsyncSession],
    s3_client: S3Client,
    temporal_env: WorkflowEnvironment,
    clean_scanner: FakeMalwareScanner,
) -> None:
    upload_id = uuid4()
    content = b"m" * TOTAL_SIZE

    async with media_execution_plane(
        database=database,
        s3_client=s3_client,
        scanner=clean_scanner,
        temporal_env=temporal_env,
    ) as client:
        prepare = await api_client.put(
            uploads_url(upload_id),
            headers=user_headers,
            json=create_upload_body(filename="multi.bin", size_bytes=TOTAL_SIZE),
        )
        assert prepare.status_code == HTTPStatus.CREATED
        assert prepare.json()["upload"]["mode"] == "multipart"
        asset_id = prepare.json()["upload"]["assetId"]

        sign = await api_client.post(
            f"{uploads_url(upload_id)}/parts/sign",
            headers=user_headers,
            json={"partNumbers": [1]},
        )
        assert sign.status_code == HTTPStatus.OK
        grant = sign.json()[0]
        etag = await put_to_presigned(grant["url"], content, content_type=None)

        complete = await api_client.post(
            f"{uploads_url(upload_id)}/complete",
            headers=user_headers,
            json={"parts": [{"partNumber": 1, "etag": etag}]},
        )
        assert complete.status_code == HTTPStatus.OK

        await drain_outbox(database, client)
        await await_ingestion(client, upload_id)

        asset = await api_client.get(assets_url(asset_id), headers=user_headers)
        assert asset.json()["status"] == AssetStatus.READY.value

        download = await api_client.post(
            f"{assets_url(asset_id)}/download",
            headers=user_headers,
            json={},
        )
        assert download.status_code == HTTPStatus.OK
        async with httpx.AsyncClient(timeout=60.0) as http:
            fetched = await http.get(download.json()["url"])
        assert fetched.content == content


@pytest.mark.asyncio
async def test_abort_open_upload_reaches_deleted(
    api_client: AsyncClient,
    user_headers: dict[str, str],
    database: async_sessionmaker[AsyncSession],
    s3_client: S3Client,
    temporal_env: WorkflowEnvironment,
    clean_scanner: FakeMalwareScanner,
) -> None:
    upload_id = uuid4()

    async with media_execution_plane(
        database=database,
        s3_client=s3_client,
        scanner=clean_scanner,
        temporal_env=temporal_env,
    ) as client:
        prepare = await api_client.put(
            uploads_url(upload_id),
            headers=user_headers,
            json=create_upload_body(filename="abort.bin", size_bytes=1024),
        )
        asset_id = prepare.json()["upload"]["assetId"]

        abort = await api_client.post(f"{uploads_url(upload_id)}/abort", headers=user_headers)
        assert abort.status_code == HTTPStatus.ACCEPTED

        await run_deletion(database, client, asset_id)

        asset = await api_client.get(assets_url(asset_id), headers=user_headers)
        assert asset.json()["status"] == AssetStatus.DELETED.value
