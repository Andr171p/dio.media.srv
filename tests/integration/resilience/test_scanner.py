"""R-07, R-09..R-11: scanner kill / outage / recovery within and past retry budget."""

from __future__ import annotations

import asyncio
from datetime import timedelta
from http import HTTPStatus

import pytest
from ddf.infra.s3 import S3Client
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from temporalio.client import WorkflowFailureError
from temporalio.common import RetryPolicy
from temporalio.testing import WorkflowEnvironment

from src.application.security.exceptions import ScannerUnavailableError
from src.domain.assets.types import AssetStatus
from src.infra.temporal import policies as temporal_policies
from src.infra.temporal.workflows import ingestion as ingestion_workflow
from tests.integration.helpers import assets_url, prepare_put_complete, response_error_code
from tests.integration.pipeline.harness import (
    FlakyScanner,
    HangableScanner,
    await_ingestion,
    drain_outbox,
    media_execution_plane,
)

pytestmark = [pytest.mark.integration, pytest.mark.resilience, pytest.mark.security]

CONTENT = b"resilience-scanner-payload"


@pytest.mark.asyncio
async def test_r07_scan_retry_after_worker_kill_simulation(
    api_client: AsyncClient,
    user_headers: dict[str, str],
    database: async_sessionmaker[AsyncSession],
    s3_client: S3Client,
    temporal_env: WorkflowEnvironment,
) -> None:
    """R-07: activity failure mid-scan retries and eventually reaches READY."""
    scanner = FlakyScanner(fail_times=2, error=RuntimeError("security worker killed"))

    async with media_execution_plane(
        database=database,
        s3_client=s3_client,
        scanner=scanner,
        temporal_env=temporal_env,
    ) as client:
        upload_id, asset_id = await prepare_put_complete(
            api_client,
            user_headers,
            content=CONTENT,
            filename="r07.bin",
        )
        await drain_outbox(database, client)
        await await_ingestion(client, upload_id)

        assert scanner.calls >= 3
        asset = await api_client.get(assets_url(asset_id), headers=user_headers)
        assert asset.json()["status"] == AssetStatus.READY.value


@pytest.mark.asyncio
async def test_r09_r10_scanner_outage_then_recovery(
    api_client: AsyncClient,
    user_headers: dict[str, str],
    database: async_sessionmaker[AsyncSession],
    s3_client: S3Client,
    temporal_env: WorkflowEnvironment,
) -> None:
    """R-09/R-10: while scanner is down asset stays quarantined; recovery continues ingestion."""
    scanner = HangableScanner()

    async with media_execution_plane(
        database=database,
        s3_client=s3_client,
        scanner=scanner,
        temporal_env=temporal_env,
    ) as client:
        upload_id, asset_id = await prepare_put_complete(
            api_client,
            user_headers,
            content=CONTENT,
            filename="r09.bin",
        )
        await drain_outbox(database, client)

        for _ in range(100):
            if scanner.entered.is_set():
                break
            await asyncio.sleep(0.05)
        assert scanner.entered.is_set()

        mid = await api_client.get(assets_url(asset_id), headers=user_headers)
        assert mid.json()["status"] == AssetStatus.QUARANTINED.value

        download = await api_client.post(
            f"{assets_url(asset_id)}/download",
            headers=user_headers,
            json={},
        )
        assert download.status_code == HTTPStatus.CONFLICT
        assert response_error_code(download.json()) == "asset_not_ready"

        scanner.release()
        await await_ingestion(client, upload_id)

        ready = await api_client.get(assets_url(asset_id), headers=user_headers)
        assert ready.json()["status"] == AssetStatus.READY.value


@pytest.mark.asyncio
async def test_r11_scanner_outage_past_retry_budget_records_failure(
    api_client: AsyncClient,
    user_headers: dict[str, str],
    database: async_sessionmaker[AsyncSession],
    s3_client: S3Client,
    temporal_env: WorkflowEnvironment,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """R-11: permanent scanner unavailability exhausts retries → not READY."""
    short_retry = RetryPolicy(
        initial_interval=timedelta(milliseconds=20),
        backoff_coefficient=1.0,
        maximum_interval=timedelta(milliseconds=20),
        maximum_attempts=3,
    )
    monkeypatch.setattr(temporal_policies, "SECURITY_RETRY", short_retry)
    monkeypatch.setattr(ingestion_workflow, "SECURITY_RETRY", short_retry)

    scanner = FlakyScanner(
        fail_times=20,
        error=ScannerUnavailableError("ClamAV connection timed out."),
    )

    async with media_execution_plane(
        database=database,
        s3_client=s3_client,
        scanner=scanner,
        temporal_env=temporal_env,
    ) as client:
        upload_id, asset_id = await prepare_put_complete(
            api_client,
            user_headers,
            content=CONTENT,
            filename="r11.bin",
        )
        await drain_outbox(database, client)

        with pytest.raises(WorkflowFailureError):
            await await_ingestion(client, upload_id)

        asset = await api_client.get(assets_url(asset_id), headers=user_headers)
        assert asset.json()["status"] != AssetStatus.READY.value
        assert scanner.calls >= 3
