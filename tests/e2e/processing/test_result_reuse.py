"""P0: create reuse and fingerprint reuse without extra provider calls."""

from __future__ import annotations

import pytest

from tests.e2e.audio import build_pcm_wav
from tests.support.clients.media import MediaClient
from tests.support.clients.simulator import SimulatorAdmin

pytestmark = [pytest.mark.e2e, pytest.mark.slow]


@pytest.mark.asyncio
async def test_repeated_create_reuses_active_job(
    media_client: MediaClient,
    simulator_admin: SimulatorAdmin,
) -> None:
    asset = await media_client.upload_asset(build_pcm_wav(duration_ms=400), filename="reuse-active.wav")
    await media_client.wait_for_asset_ready(asset["id"])
    params = {"profile": "fast", "language": "ru"}

    first = await media_client.create_processing_job(asset["id"], params=params)
    second = await media_client.create_processing_job(asset["id"], params=params)

    assert first["id"] == second["id"]
    completed = await media_client.wait_for_processing(asset["id"], first["id"])
    assert completed["status"] == "succeeded"
    assert await simulator_admin.submission_count() == 1


@pytest.mark.asyncio
async def test_repeated_processing_of_ready_asset_reuses_result(
    media_client: MediaClient,
    simulator_admin: SimulatorAdmin,
) -> None:
    asset = await media_client.upload_asset(build_pcm_wav(duration_ms=400), filename="reuse-done.wav")
    await media_client.wait_for_asset_ready(asset["id"])
    params = {"profile": "fast", "language": "ru"}

    first = await media_client.create_processing_job(asset["id"], params=params)
    completed = await media_client.wait_for_processing(asset["id"], first["id"])
    assert completed["status"] == "succeeded"
    submissions_after_first = await simulator_admin.submission_count()

    second = await media_client.create_processing_job(asset["id"], params=params)
    assert second["id"] == first["id"]
    assert second["status"] == "succeeded"
    assert await simulator_admin.submission_count() == submissions_after_first
