"""Live smoke against real AI Tunnel (paid). Skipped unless MEDIA_LIVE=1."""

from __future__ import annotations

import os

import pytest

pytestmark = [pytest.mark.live_provider, pytest.mark.slow]


@pytest.mark.asyncio
async def test_aitunnel_live_smoke_requires_credentials() -> None:
    if os.getenv("MEDIA_LIVE") != "1":
        pytest.skip("Set MEDIA_LIVE=1 and real AITUNNEL_* to run")
    if not os.getenv("AITUNNEL_API_KEY"):
        pytest.skip("AITUNNEL_API_KEY required")

    from pathlib import Path

    from src.application.transcription.dtos import TranscriptionSpec
    from src.application.transcription.types import TranscriptionProfile
    from src.infra.aitunnel import AiTunnelConfig, AiTunnelSpeechRecognizer
    from tests.e2e.audio import build_pcm_wav

    tmp = Path(os.getenv("TMP", "/tmp")) / "live-aitunnel.wav"
    tmp.write_bytes(build_pcm_wav(duration_ms=800))
    recognizer = AiTunnelSpeechRecognizer(AiTunnelConfig())  # type: ignore[call-arg]
    try:
        spec = TranscriptionSpec(profile=TranscriptionProfile.FAST, language="ru")
        recognizer.validate(spec, model="whisper-1")
        result = await recognizer.recognize(tmp, spec, model="whisper-1", duration_ms=800)
        assert result.payload is not None
    finally:
        await recognizer.close()
        tmp.unlink(missing_ok=True)
