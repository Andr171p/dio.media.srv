"""E2E OCR через Provider Simulator (без ONNX и без платного Yandex)."""

from __future__ import annotations

import json
from io import BytesIO

import pytest
from PIL import Image, ImageDraw, ImageFont

from tests.support.clients.media import MediaClient
from tests.support.clients.simulator import SimulatorAdmin
from tests.support.provider_simulator.scenarios import ProviderScenario

pytestmark = [pytest.mark.e2e, pytest.mark.slow]


def _png_bytes(*, text: str = "DIOS") -> bytes:
    image = Image.new("RGB", (240, 80), (255, 255, 255))
    draw = ImageDraw.Draw(image)
    draw.text((20, 25), text, fill=(0, 0, 0), font=ImageFont.load_default())
    buffer = BytesIO()
    image.save(buffer, format="PNG")
    return buffer.getvalue()


@pytest.mark.asyncio
async def test_e2e01_ocr_fast_succeeds_and_returns_artifact(
    media_client: MediaClient,
    simulator_admin: SimulatorAdmin,
) -> None:
    await simulator_admin.set_scenario(ProviderScenario.SUCCESS)

    asset = await media_client.upload_asset(_png_bytes(), filename="shot.png", content_type="image/png")
    await media_client.wait_for_asset_ready(asset["id"])

    job = await media_client.create_processing_job(
        asset["id"],
        operation="ocr",
        params={"mode": "fast", "languages": ["en", "ru"]},
    )
    completed = await media_client.wait_for_processing(asset["id"], job["id"])

    assert completed["status"] == "succeeded"
    assert completed["artifacts"]
    assert completed["artifacts"][0]["type"] == "ocr"

    data = await media_client.download_asset_bytes(completed["artifacts"][0]["id"])
    payload = json.loads(data)
    assert "text" in payload
    assert payload.get("width")
    assert payload.get("height")


@pytest.mark.asyncio
async def test_e2e02_ocr_accuracy_uses_cloud_path(
    media_client: MediaClient,
    simulator_admin: SimulatorAdmin,
) -> None:
    await simulator_admin.set_scenario(ProviderScenario.SUCCESS)

    asset = await media_client.upload_asset(_png_bytes(text="ACC"), filename="acc.png", content_type="image/png")
    await media_client.wait_for_asset_ready(asset["id"])

    job = await media_client.create_processing_job(
        asset["id"],
        operation="ocr",
        params={"mode": "accuracy", "languages": ["ru"]},
    )
    completed = await media_client.wait_for_processing(asset["id"], job["id"])

    assert completed["status"] == "succeeded"
    assert completed["result"] is not None
