"""R-01..R-04: outbox retains intent when Temporal/processor is down; recovery is idempotent."""

from __future__ import annotations

from http import HTTPStatus

import pytest
from ddf.infra.s3 import S3Client
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from temporalio.testing import WorkflowEnvironment

from src.domain.assets.types import AssetStatus
from tests.integration.helpers import (
    assets_url,
    count_pending_outbox,
    fetch_outbox_types,
    prepare_put_complete,
    requeue_outbox_type,
)
from tests.integration.pipeline.harness import (
    await_ingestion,
    drain_outbox,
    media_execution_plane,
)
from tests.support.fakes.security import FakeMalwareScanner

pytestmark = [pytest.mark.integration, pytest.mark.resilience]

CONTENT = b"resilience-outbox-payload"


@pytest.mark.asyncio
async def test_r01_r03_completion_intent_stays_in_outbox_without_processor(
    api_client: AsyncClient,
    user_headers: dict[str, str],
    database: async_sessionmaker[AsyncSession],
) -> None:
    """Without outbox drain / workers, API still persists completion intent."""
    upload_id, asset_id = await prepare_put_complete(
        api_client,
        user_headers,
        content=CONTENT,
        filename="r01.bin",
    )

    types = await fetch_outbox_types(database)
    assert "upload.completion_requested" in types
    assert await count_pending_outbox(database) >= 1

    asset = await api_client.get(assets_url(asset_id), headers=user_headers)
    assert asset.status_code == HTTPStatus.OK
    assert asset.json()["status"] == AssetStatus.PENDING.value

    # No Temporal client involved — intent must not be lost.
    assert upload_id


@pytest.mark.asyncio
async def test_r02_backlog_runs_when_execution_plane_starts(
    api_client: AsyncClient,
    user_headers: dict[str, str],
    database: async_sessionmaker[AsyncSession],
    s3_client: S3Client,
    temporal_env: WorkflowEnvironment,
    clean_scanner: FakeMalwareScanner,
) -> None:
    """R-02: after Temporal/workers become available, pending outbox starts ingestion."""
    upload_id, asset_id = await prepare_put_complete(
        api_client,
        user_headers,
        content=CONTENT,
        filename="r02.bin",
    )
    assert await count_pending_outbox(database) >= 1

    async with media_execution_plane(
        database=database,
        s3_client=s3_client,
        scanner=clean_scanner,
        temporal_env=temporal_env,
    ) as client:
        await drain_outbox(database, client)
        await await_ingestion(client, upload_id)

        asset = await api_client.get(assets_url(asset_id), headers=user_headers)
        assert asset.json()["status"] == AssetStatus.READY.value


@pytest.mark.asyncio
async def test_r04_requeued_outbox_does_not_duplicate_workflow(
    api_client: AsyncClient,
    user_headers: dict[str, str],
    database: async_sessionmaker[AsyncSession],
    s3_client: S3Client,
    temporal_env: WorkflowEnvironment,
    clean_scanner: FakeMalwareScanner,
) -> None:
    """R-04: redelivery after start_workflow must not start a second ingestion."""
    upload_id, asset_id = await prepare_put_complete(
        api_client,
        user_headers,
        content=CONTENT,
        filename="r04.bin",
    )

    async with media_execution_plane(
        database=database,
        s3_client=s3_client,
        scanner=clean_scanner,
        temporal_env=temporal_env,
    ) as client:
        await drain_outbox(database, client)
        await await_ingestion(client, upload_id)

        requeued = await requeue_outbox_type(database, "upload.completion_requested")
        assert requeued >= 1

        await drain_outbox(database, client)

        asset = await api_client.get(assets_url(asset_id), headers=user_headers)
        assert asset.json()["status"] == AssetStatus.READY.value
        assert (await fetch_outbox_types(database)).count("media.asset.ready") == 1
