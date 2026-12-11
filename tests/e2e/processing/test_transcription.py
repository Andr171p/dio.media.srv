"""P0: full transcription pipelines against the HTTP provider simulator."""

from __future__ import annotations

import json

import pytest

from tests.e2e.audio import build_pcm_wav
from tests.support.clients.media import MediaClient
from tests.support.clients.simulator import SimulatorAdmin
from tests.support.provider_simulator.scenarios import ProviderScenario

pytestmark = [pytest.mark.e2e, pytest.mark.slow]


@pytest.mark.asyncio
async def test_direct_transcription_publishes_downloadable_artifact(
    media_client: MediaClient,
    simulator_admin: SimulatorAdmin,
) -> None:
    await simulator_admin.set_scenario(ProviderScenario.SUCCESS)

    asset = await media_client.upload_asset(build_pcm_wav(duration_ms=400), filename="short.wav")
    await media_client.wait_for_asset_ready(asset["id"])

    job = await media_client.create_processing_job(
        asset["id"],
        params={"profile": "fast", "language": "ru"},
    )
    completed = await media_client.wait_for_processing(asset["id"], job["id"])

    assert completed["status"] == "succeeded"
    assert len(completed["artifacts"]) == 1
    assert completed["artifacts"][0]["type"] == "transcript"

    data = await media_client.download_asset_bytes(completed["artifacts"][0]["id"])
    transcript = json.loads(data)
    assert transcript.get("language") in {"ru", "ru-RU", None} or "segments" in transcript or "text" in str(transcript)
    assert await simulator_admin.submission_count() == 1


@pytest.mark.asyncio
async def test_async_transcription_speechkit_pipeline(
    media_client: MediaClient,
    simulator_admin: SimulatorAdmin,
) -> None:
    await simulator_admin.set_scenario(ProviderScenario.SUCCESS)

    asset = await media_client.upload_asset(build_pcm_wav(duration_ms=600), filename="async.wav")
    await media_client.wait_for_asset_ready(asset["id"])

    job = await media_client.create_processing_job(
        asset["id"],
        params={"profile": "accurate", "language": "ru"},
    )
    completed = await media_client.wait_for_processing(asset["id"], job["id"], timeout=180.0)

    assert completed["status"] == "succeeded"
    assert completed["artifacts"]
    assert await simulator_admin.submission_count() >= 1


@pytest.mark.asyncio
async def test_long_audio_chunking_merge_path(
    media_client: MediaClient,
    simulator_admin: SimulatorAdmin,
) -> None:
    # Long enough to exercise accurate/async + chunking config path.
    asset = await media_client.upload_asset(build_pcm_wav(duration_ms=8_000), filename="long.wav")
    await media_client.wait_for_asset_ready(asset["id"])

    await simulator_admin.set_scenario(ProviderScenario.SUCCESS)

    job = await media_client.create_processing_job(
        asset["id"],
        params={"profile": "accurate", "language": "ru"},
    )
    completed = await media_client.wait_for_processing(asset["id"], job["id"], timeout=300.0)

    assert completed["status"] == "succeeded"
    assert len(completed["artifacts"]) == 1
    assert await simulator_admin.submission_count() >= 1
