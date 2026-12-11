"""P0/P1: security-related processing guarantees."""

from __future__ import annotations

import pytest

from tests.e2e.audio import build_pcm_wav
from tests.e2e.harness.workers import EICAR_MARKER
from tests.support.clients.media import MediaClient

pytestmark = [pytest.mark.e2e, pytest.mark.slow]


@pytest.mark.asyncio
async def test_infected_upload_never_reaches_ready_for_processing(media_client: MediaClient) -> None:
    payload = build_pcm_wav(duration_ms=200) + EICAR_MARKER
    asset = await media_client.upload_asset(payload, filename="eicar.wav")
    rejected = await media_client.wait_for_asset_status(asset["id"], "rejected", timeout=90.0)
    assert rejected["status"] == "rejected"


@pytest.mark.asyncio
@pytest.mark.skip(
    reason=(
        "P1: generated artifact security rejection covered in unit/integration; "
        "wire when publication path exposes it via HTTP"
    )
)
async def test_generated_asset_security_rejection_placeholder() -> None:
    pass
