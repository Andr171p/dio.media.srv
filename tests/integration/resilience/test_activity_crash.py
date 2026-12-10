"""R-05/R-06/R-08: crash after successful side effect; retry is idempotent."""

from __future__ import annotations

import pytest
from ddf.infra.s3 import S3Client
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from temporalio.testing import WorkflowEnvironment

from src.application.ingestion import commands as ingestion_commands
from src.application.security import commands as security_commands
from src.domain.assets.types import AssetStatus
from src.infra.temporal.activities import ingestion as ingestion_activities
from tests.support.fakes.security import FakeMalwareScanner
from tests.integration.helpers import assets_url, fetch_outbox_types, prepare_put_complete
from tests.integration.pipeline.harness import (
    await_ingestion,
    drain_outbox,
    fail_after_success,
    media_execution_plane,
)

pytestmark = [pytest.mark.integration, pytest.mark.resilience]

CONTENT = b"resilience-crash-payload"


@pytest.mark.asyncio
async def test_r05_crash_after_finalize_side_effect_recovers(
    api_client: AsyncClient,
    user_headers: dict[str, str],
    database: async_sessionmaker[AsyncSession],
    s3_client: S3Client,
    temporal_env: WorkflowEnvironment,
    clean_scanner: FakeMalwareScanner,
) -> None:
    """R-05: fail after S3 finalize succeeds; retry completes ingestion."""
    async with (
        fail_after_success(ingestion_activities, "finalize_upload", times=1),
        media_execution_plane(
            database=database,
            s3_client=s3_client,
            scanner=clean_scanner,
            temporal_env=temporal_env,
        ) as client,
    ):
        upload_id, asset_id = await prepare_put_complete(
            api_client,
            user_headers,
            content=CONTENT,
            filename="r05.bin",
        )
        await drain_outbox(database, client)
        await await_ingestion(client, upload_id)

        asset = await api_client.get(assets_url(asset_id), headers=user_headers)
        assert asset.json()["status"] == AssetStatus.READY.value


@pytest.mark.asyncio
async def test_r06_crash_after_accept_commit_is_idempotent(
    api_client: AsyncClient,
    user_headers: dict[str, str],
    database: async_sessionmaker[AsyncSession],
    s3_client: S3Client,
    temporal_env: WorkflowEnvironment,
    clean_scanner: FakeMalwareScanner,
) -> None:
    """R-06: crash after PG accept commit; retry accept is idempotent → READY."""
    async with (
        fail_after_success(ingestion_commands, "accept_upload", times=1),
        media_execution_plane(
            database=database,
            s3_client=s3_client,
            scanner=clean_scanner,
            temporal_env=temporal_env,
        ) as client,
    ):
        upload_id, asset_id = await prepare_put_complete(
            api_client,
            user_headers,
            content=CONTENT,
            filename="r06.bin",
        )
        await drain_outbox(database, client)
        await await_ingestion(client, upload_id)

        asset = await api_client.get(assets_url(asset_id), headers=user_headers)
        assert asset.json()["status"] == AssetStatus.READY.value


@pytest.mark.asyncio
async def test_r08_crash_after_ready_commit_no_duplicate_ready_event(
    api_client: AsyncClient,
    user_headers: dict[str, str],
    database: async_sessionmaker[AsyncSession],
    s3_client: S3Client,
    temporal_env: WorkflowEnvironment,
    clean_scanner: FakeMalwareScanner,
) -> None:
    """R-08: crash after READY commit; retry apply must not emit a second AssetReady."""
    async with (
        fail_after_success(security_commands, "apply_security_report", times=1),
        media_execution_plane(
            database=database,
            s3_client=s3_client,
            scanner=clean_scanner,
            temporal_env=temporal_env,
        ) as client,
    ):
        upload_id, asset_id = await prepare_put_complete(
            api_client,
            user_headers,
            content=CONTENT,
            filename="r08.bin",
        )
        await drain_outbox(database, client)
        await await_ingestion(client, upload_id)

        asset = await api_client.get(assets_url(asset_id), headers=user_headers)
        assert asset.json()["status"] == AssetStatus.READY.value
        assert (await fetch_outbox_types(database)).count("media.asset.ready") == 1
