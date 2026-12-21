"""Live smoke against real AI Tunnel (paid). Skipped unless MEDIA_LIVE=1."""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from tests.e2e.audio import build_pcm_wav
from tests.e2e.harness.env import LIVE_FAST_MODEL_ID

pytestmark = [pytest.mark.live_provider, pytest.mark.slow]


@pytest.mark.asyncio
async def test_aitunnel_direct_recognize_smoke() -> None:
    if os.getenv("MEDIA_LIVE") != "1":
        pytest.skip("Set MEDIA_LIVE=1 and real AITUNNEL_* to run")

    from tests.e2e.harness.env import apply_e2e_env

    apply_e2e_env(providers="live")
    if not os.getenv("AITUNNEL_API_KEY"):
        pytest.skip("AITUNNEL_API_KEY required")

    from src.application.transcription.dtos import TranscriptionSpec
    from src.application.transcription.types import TranscriptionProfile
    from src.infra.providers.aitunnel import AiTunnelConfig, AiTunnelSpeechRecognizer

    tmp = Path(os.getenv("TMP", "/tmp")) / "live-aitunnel.wav"
    tmp.write_bytes(build_pcm_wav(duration_ms=800))
    recognizer = AiTunnelSpeechRecognizer(AiTunnelConfig())  # type: ignore[call-arg]
    try:
        spec = TranscriptionSpec(profile=TranscriptionProfile.FAST, language="ru")
        recognizer.validate(spec, model=LIVE_FAST_MODEL_ID)
        result = await recognizer.recognize(tmp, spec, model=LIVE_FAST_MODEL_ID, duration_ms=800)
        assert result.result is not None
    finally:
        await recognizer.close()
        tmp.unlink(missing_ok=True)
