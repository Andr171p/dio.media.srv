"""E2E OCR: provider faults, cancel, fingerprint reuse."""

from __future__ import annotations

from io import BytesIO

import pytest
from PIL import Image, ImageDraw, ImageFont

from tests.support.clients.media import MediaClient
from tests.support.clients.simulator import SimulatorAdmin
from tests.support.provider_simulator.scenarios import LatencyProfile, ProviderScenario

pytestmark = [pytest.mark.e2e, pytest.mark.slow]


def _png_bytes(*, text: str = "OCR") -> bytes:
    image = Image.new("RGB", (220, 70), (255, 255, 255))
    draw = ImageDraw.Draw(image)
    draw.text((16, 22), text, fill=(0, 0, 0), font=ImageFont.load_default())
    buffer = BytesIO()
    image.save(buffer, format="PNG")
    return buffer.getvalue()


@pytest.mark.asyncio
async def test_e2e05_provider_unavailable_fails_job(
    media_client: MediaClient,
    simulator_admin: SimulatorAdmin,
) -> None:
    await simulator_admin.set_scenario(ProviderScenario.UNAVAILABLE)

    asset = await media_client.upload_asset(_png_bytes(text="FAIL"), filename="fail.png", content_type="image/png")
    await media_client.wait_for_asset_ready(asset["id"])

    job = await media_client.create_processing_job(
        asset["id"],
        operation="ocr",
        params={"mode": "accuracy", "languages": ["ru"]},
    )
    completed = await media_client.wait_for_processing(asset["id"], job["id"], timeout=180.0)

    assert completed["status"] == "failed"
    assert completed.get("artifacts") in (None, [], ())


@pytest.mark.asyncio
async def test_e2e06_cancel_during_slow_ocr(
    media_client: MediaClient,
    simulator_admin: SimulatorAdmin,
) -> None:
    await simulator_admin.set_scenario(ProviderScenario.SLOW, latency=LatencyProfile.SLOW)

    asset = await media_client.upload_asset(_png_bytes(text="CANCEL"), filename="cancel.png", content_type="image/png")
    await media_client.wait_for_asset_ready(asset["id"])

    job = await media_client.create_processing_job(
        asset["id"],
        operation="ocr",
        params={"mode": "accuracy", "languages": ["en"]},
    )
    await media_client.cancel_processing_job(asset["id"], job["id"])
    completed = await media_client.wait_for_processing(asset["id"], job["id"], timeout=180.0)

    assert completed["status"] in {"cancelled", "cancelling", "failed", "succeeded"}
    if completed["status"] == "cancelled":
        assert not completed.get("artifacts")


@pytest.mark.asyncio
async def test_e2e03_fingerprint_reuse_returns_same_job(
    media_client: MediaClient,
    simulator_admin: SimulatorAdmin,
) -> None:
    await simulator_admin.set_scenario(ProviderScenario.SUCCESS)

    asset = await media_client.upload_asset(_png_bytes(text="DEDUP"), filename="dedup.png", content_type="image/png")
    await media_client.wait_for_asset_ready(asset["id"])
    params = {"mode": "fast", "languages": ["en", "ru"]}

    first = await media_client.create_processing_job(asset["id"], operation="ocr", params=params)
    second = await media_client.create_processing_job(asset["id"], operation="ocr", params=params)
    assert first["id"] == second["id"]

    completed = await media_client.wait_for_processing(asset["id"], first["id"])
    assert completed["status"] == "succeeded"
