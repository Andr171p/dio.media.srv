"""Cleanup / deletion lifecycle around processing."""

from __future__ import annotations

from http import HTTPStatus
from uuid import UUID

import pytest
from ddf.infra.s3 import S3Client, S3Config

from src.application.processing.workspace import processing_workspace_prefix
from tests.e2e.audio import build_pcm_wav
from tests.e2e.harness.env import apply_e2e_env
from tests.integration.helpers import response_error_code
from tests.support.clients.eventually import eventually
from tests.support.clients.media import MediaClient
from tests.support.clients.simulator import SimulatorAdmin
from tests.support.provider_simulator.scenarios import LatencyProfile, ProviderScenario

pytestmark = [pytest.mark.e2e, pytest.mark.slow]


async def _workspace_object_count(job_id: UUID) -> int:
    apply_e2e_env()
    storage = S3Client(S3Config())  # type: ignore[call-arg]
    prefix = processing_workspace_prefix(job_id)
    count = 0
    async for _item in storage.list_object_versions(prefix=prefix):
        count += 1
    return count


@pytest.mark.asyncio
async def test_delete_source_asset_respects_processing_lifecycle(
    media_client: MediaClient,
    simulator_admin: SimulatorAdmin,
) -> None:
    await simulator_admin.set_scenario(ProviderScenario.SLOW, latency=LatencyProfile.SLOW)

    asset = await media_client.upload_asset(build_pcm_wav(duration_ms=500), filename="cleanup-src.wav")
    await media_client.wait_for_asset_ready(asset["id"])

    job = await media_client.create_processing_job(
        asset["id"],
        params={"profile": "fast", "language": "ru"},
    )

    blocked = await media_client.delete_asset(asset["id"], expect_status=HTTPStatus.CONFLICT)
    assert response_error_code(blocked.json()) == "asset_has_active_processing"

    await media_client.cancel_processing_job(asset["id"], job["id"])
    completed = await media_client.wait_for_processing(asset["id"], job["id"], timeout=180.0)
    assert completed["status"] in {"cancelled", "failed", "succeeded"}

    await media_client.delete_asset(asset["id"], expect_status=HTTPStatus.ACCEPTED)


@pytest.mark.asyncio
async def test_delete_result_artifact_blocks_reuse(
    media_client: MediaClient,
    simulator_admin: SimulatorAdmin,
) -> None:
    await simulator_admin.set_scenario(ProviderScenario.SUCCESS)

    asset = await media_client.upload_asset(build_pcm_wav(duration_ms=400), filename="cleanup-reuse.wav")
    await media_client.wait_for_asset_ready(asset["id"])
    params = {"profile": "fast", "language": "ru"}

    first = await media_client.create_processing_job(asset["id"], params=params)
    completed = await media_client.wait_for_processing(asset["id"], first["id"])
    assert completed["status"] == "succeeded"
    artifacts = completed.get("artifacts") or []
    assert artifacts, completed
    artifact_id = UUID(str(artifacts[0]["id"]))
    submissions_after_first = await simulator_admin.submission_count()

    await media_client.delete_asset(artifact_id, expect_status=HTTPStatus.ACCEPTED)
    await media_client.wait_for_asset_status(artifact_id, "deleting", timeout=60.0)

    second = await media_client.create_processing_job(asset["id"], params=params)
    assert second["id"] != first["id"]
    second_done = await media_client.wait_for_processing(asset["id"], second["id"])
    assert second_done["status"] == "succeeded"
    assert await simulator_admin.submission_count() > submissions_after_first


@pytest.mark.asyncio
async def test_cleanup_after_error_no_unbounded_temp_growth(
    media_client: MediaClient,
    simulator_admin: SimulatorAdmin,
) -> None:
    await simulator_admin.set_scenario(ProviderScenario.UNAVAILABLE)

    asset = await media_client.upload_asset(build_pcm_wav(duration_ms=400), filename="cleanup-fail.wav")
    await media_client.wait_for_asset_ready(asset["id"])

    job = await media_client.create_processing_job(
        asset["id"],
        params={"profile": "fast", "language": "ru"},
    )
    completed = await media_client.wait_for_processing(asset["id"], job["id"], timeout=180.0)
    assert completed["status"] == "failed"

    job_id = UUID(str(job["id"]))
    await eventually(
        lambda: _workspace_object_count(job_id),
        lambda count: count == 0,
        timeout=60.0,
    )
