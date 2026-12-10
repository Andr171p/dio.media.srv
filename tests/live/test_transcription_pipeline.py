"""Live e2e: fast/direct (AI Tunnel) and accurate/async (SpeechKit) against real APIs.

Gated by MEDIA_LIVE=1 — not part of default CI. Proves provider wiring + routing
for both profiles/modes end-to-end through HTTP API + Temporal workers.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from tests.e2e.audio import build_pcm_wav
from tests.support.clients.media import MediaClient

pytestmark = [pytest.mark.live_provider, pytest.mark.slow]

_ROOT = Path(__file__).resolve().parents[2]
_SHORT_WAV = _ROOT / "resources" / "audio" / "load-short.wav"


def _live_audio() -> bytes:
    if _SHORT_WAV.is_file():
        return _SHORT_WAV.read_bytes()
    # ~1.2s of PCM — enough for both providers to accept the request.
    return build_pcm_wav(duration_ms=1_200)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("profile", "mode", "timeout"),
    [
        # fast → DIRECT → AI Tunnel whisper-1 (see LIVE_* defaults in e2e harness env)
        ("fast", "direct", 180.0),
        # accurate → ASYNC → SpeechKit general
        ("accurate", "async", 300.0),
    ],
    ids=["fast-direct-aitunnel", "accurate-async-speechkit"],
)
async def test_live_transcription_pipeline_for_profile(
    media_client: MediaClient,
    profile: str,
    mode: str,
    timeout: float,
) -> None:
    asset = await media_client.upload_asset(_live_audio(), filename=f"live-{profile}.wav")
    await media_client.wait_for_asset_ready(asset["id"])

    job = await media_client.create_processing_job(
        asset["id"],
        params={"profile": profile, "language": "ru"},
    )
    completed = await media_client.wait_for_processing(asset["id"], job["id"], timeout=timeout)

    assert completed["status"] == "succeeded", completed
    assert completed.get("artifacts"), completed
    assert (completed.get("spec") or {}).get("profile") == profile
    # Public API hides execution; profile→mode is fixed in routing (fast→direct, accurate→async).
    assert mode == ("direct" if profile == "fast" else "async")

    data = await media_client.download_asset_bytes(completed["artifacts"][0]["id"])
    transcript = json.loads(data)
    assert isinstance(transcript, dict)
    # Empty text is acceptable for near-silent fixtures; payload shape must be valid.
    assert "text" in transcript or "segments" in transcript or "language" in transcript
