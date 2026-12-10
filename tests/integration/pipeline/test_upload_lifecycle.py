import asyncio
from http import HTTPStatus
from uuid import uuid4

import httpx
import pytest
from ddf.infra.s3 import S3Client
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from temporalio.testing import WorkflowEnvironment

from src.domain.assets.security import SecurityVerdict
from src.domain.assets.types import AssetStatus
from tests.support.fakes.security import FakeMalwareScanner
from tests.integration.helpers import (
    assets_url,
    create_upload_body,
    fetch_outbox_types,
    put_to_presigned,
    response_error_code,
    uploads_url,
)
from tests.integration.pipeline.harness import (
    HangableScanner,
    await_deletion,
    await_ingestion,
    drain_outbox,
    force_cleanup_due,
    media_execution_plane,
    run_deletion,
)

pytestmark = [pytest.mark.integration, pytest.mark.e2e]

CONTENT = b"pipeline-single-upload-payload"


async def _prepare_put_complete(
    api_client: AsyncClient,
    headers: dict[str, str],
    *,
    content: bytes = CONTENT,
    filename: str = "pipeline.bin",
):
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
    body = complete.json()
    return upload_id, body["assetId"]


@pytest.mark.asyncio
async def test_single_upload_ready_download_delete(
    api_client: AsyncClient,
    user_headers: dict[str, str],
    database: async_sessionmaker[AsyncSession],
    s3_client: S3Client,
    temporal_env: WorkflowEnvironment,
    clean_scanner: FakeMalwareScanner,
) -> None:
    async with media_execution_plane(
        database=database,
        s3_client=s3_client,
        scanner=clean_scanner,
        temporal_env=temporal_env,
    ) as client:
        upload_id, asset_id = await _prepare_put_complete(api_client, user_headers)

        assert "upload.completion_requested" in await fetch_outbox_types(database)
        processed = await drain_outbox(database, client)
        assert processed >= 1
        await await_ingestion(client, upload_id)

        asset = await api_client.get(assets_url(asset_id), headers=user_headers)
        assert asset.status_code == HTTPStatus.OK
        assert asset.json()["status"] == AssetStatus.READY.value

        download = await api_client.post(
            f"{assets_url(asset_id)}/download",
            headers=user_headers,
            json={},
        )
        assert download.status_code == HTTPStatus.OK
        async with httpx.AsyncClient(timeout=30.0) as http:
            fetched = await http.get(download.json()["url"])
        assert fetched.status_code == HTTPStatus.OK
        assert fetched.content == CONTENT

        deleted = await api_client.delete(assets_url(asset_id), headers=user_headers)
        assert deleted.status_code == HTTPStatus.ACCEPTED

        await run_deletion(database, client, asset_id)

        final = await api_client.get(assets_url(asset_id), headers=user_headers)
        assert final.status_code == HTTPStatus.OK
        assert final.json()["status"] == AssetStatus.DELETED.value

        blocked = await api_client.post(
            f"{assets_url(asset_id)}/download",
            headers=user_headers,
            json={},
        )
        assert blocked.status_code == HTTPStatus.CONFLICT


@pytest.mark.asyncio
async def test_infected_upload_is_rejected_and_not_downloadable(
    api_client: AsyncClient,
    user_headers: dict[str, str],
    database: async_sessionmaker[AsyncSession],
    s3_client: S3Client,
    temporal_env: WorkflowEnvironment,
) -> None:
    scanner = FakeMalwareScanner(verdict=SecurityVerdict.INFECTED, signature="Eicar-Test-Signature")

    async with media_execution_plane(
        database=database,
        s3_client=s3_client,
        scanner=scanner,
        temporal_env=temporal_env,
    ) as client:
        upload_id, asset_id = await _prepare_put_complete(
            api_client,
            user_headers,
            content=b"X5O!P%@AP[4\\PZX54(P^)7CC)7}$EICAR-STANDARD-ANTIVIRUS-TEST-FILE!$H+H*",
            filename="eicar.bin",
        )
        await drain_outbox(database, client)
        await await_ingestion(client, upload_id)

        asset = await api_client.get(assets_url(asset_id), headers=user_headers)
        assert asset.json()["status"] == AssetStatus.REJECTED.value

        download = await api_client.post(
            f"{assets_url(asset_id)}/download",
            headers=user_headers,
            json={},
        )
        assert download.status_code == HTTPStatus.CONFLICT
        assert response_error_code(download.json()) == "asset_not_ready"


@pytest.mark.asyncio
async def test_delete_during_scan_prevents_ready(
    api_client: AsyncClient,
    user_headers: dict[str, str],
    database: async_sessionmaker[AsyncSession],
    s3_client: S3Client,
    temporal_env: WorkflowEnvironment,
) -> None:
    scanner = HangableScanner()

    async with media_execution_plane(
        database=database,
        s3_client=s3_client,
        scanner=scanner,
        temporal_env=temporal_env,
    ) as client:
        upload_id, asset_id = await _prepare_put_complete(api_client, user_headers)
        await drain_outbox(database, client)

        for _ in range(100):
            if scanner.entered.is_set():
                break
            await asyncio.sleep(0.05)
        assert scanner.entered.is_set()

        deleted = await api_client.delete(assets_url(asset_id), headers=user_headers)
        assert deleted.status_code == HTTPStatus.ACCEPTED

        await force_cleanup_due(database, asset_id)
        await drain_outbox(database, client)

        scanner.release()
        await await_ingestion(client, upload_id)
        await await_deletion(client, asset_id)

        final = await api_client.get(assets_url(asset_id), headers=user_headers)
        assert final.json()["status"] == AssetStatus.DELETED.value
        assert "media.asset.ready" not in await fetch_outbox_types(database)
