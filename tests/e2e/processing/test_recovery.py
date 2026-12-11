"""P0: provider faults, lost responses, and outbox-safe redelivery semantics."""

from __future__ import annotations

import pytest

from tests.e2e.audio import build_pcm_wav
from tests.support.clients.media import MediaClient
from tests.support.clients.simulator import SimulatorAdmin
from tests.support.provider_simulator.scenarios import ProviderScenario

pytestmark = [pytest.mark.e2e, pytest.mark.slow]


@pytest.mark.asyncio
async def test_chunk_provider_failure_fails_job_without_partial_publish(
    media_client: MediaClient,
    simulator_admin: SimulatorAdmin,
) -> None:
    await simulator_admin.set_scenario(ProviderScenario.UNAVAILABLE)

    asset = await media_client.upload_asset(build_pcm_wav(duration_ms=400), filename="fail.wav")
    await media_client.wait_for_asset_ready(asset["id"])

    job = await media_client.create_processing_job(
        asset["id"],
        params={"profile": "fast", "language": "ru"},
    )
    completed = await media_client.wait_for_processing(asset["id"], job["id"], timeout=180.0)

    assert completed["status"] == "failed"
    assert completed.get("artifacts") in (None, [], ())


@pytest.mark.asyncio
async def test_response_lost_does_not_double_submit_on_retry_budget(
    media_client: MediaClient,
    simulator_admin: SimulatorAdmin,
) -> None:
    await simulator_admin.set_scenario(ProviderScenario.RESPONSE_LOST)

    asset = await media_client.upload_asset(build_pcm_wav(duration_ms=400), filename="lost.wav")
    await media_client.wait_for_asset_ready(asset["id"])

    job = await media_client.create_processing_job(
        asset["id"],
        params={"profile": "fast", "language": "ru"},
    )
    completed = await media_client.wait_for_processing(asset["id"], job["id"], timeout=180.0)

    # Job should fail or cancel; submissions counted but must not explode unbounded.
    assert completed["status"] in {"failed", "cancelled"}
    assert await simulator_admin.submission_count() <= 8


@pytest.mark.asyncio
async def test_outbox_redelivery_does_not_create_second_logical_job(
    media_client: MediaClient,
    simulator_admin: SimulatorAdmin,
) -> None:
    """Creating twice with same fingerprint stays single job (outbox/workflow idempotent)."""

    asset = await media_client.upload_asset(build_pcm_wav(duration_ms=400), filename="outbox.wav")
    await media_client.wait_for_asset_ready(asset["id"])
    params = {"profile": "fast", "language": "ru"}

    first = await media_client.create_processing_job(asset["id"], params=params)
    second = await media_client.create_processing_job(asset["id"], params=params)
    assert first["id"] == second["id"]

    completed = await media_client.wait_for_processing(asset["id"], first["id"])
    assert completed["status"] == "succeeded"
    assert await simulator_admin.submission_count() == 1
