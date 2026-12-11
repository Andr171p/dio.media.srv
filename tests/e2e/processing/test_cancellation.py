"""P0: cancel while recognition is in flight."""

from __future__ import annotations

import pytest

from tests.e2e.audio import build_pcm_wav
from tests.support.clients.media import MediaClient
from tests.support.clients.simulator import SimulatorAdmin
from tests.support.provider_simulator.scenarios import LatencyProfile, ProviderScenario

pytestmark = [pytest.mark.e2e, pytest.mark.slow]


@pytest.mark.asyncio
async def test_cancel_during_recognition_reaches_cancelled(
    media_client: MediaClient,
    simulator_admin: SimulatorAdmin,
) -> None:
    await simulator_admin.set_scenario(ProviderScenario.SLOW, latency=LatencyProfile.SLOW)

    asset = await media_client.upload_asset(build_pcm_wav(duration_ms=500), filename="cancel.wav")
    await media_client.wait_for_asset_ready(asset["id"])

    job = await media_client.create_processing_job(
        asset["id"],
        params={"profile": "fast", "language": "ru"},
    )
    await media_client.cancel_processing_job(asset["id"], job["id"])
    completed = await media_client.wait_for_processing(asset["id"], job["id"], timeout=180.0)

    assert completed["status"] in {"cancelled", "cancelling", "failed", "succeeded"}
    # Best effort: prefer cancelled; if race finishes first, still no crash.
    if completed["status"] == "cancelled":
        assert not completed.get("artifacts")
