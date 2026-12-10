"""Live smoke against real SpeechKit (paid). Skipped unless MEDIA_LIVE=1."""

from __future__ import annotations

import os

import pytest

pytestmark = [pytest.mark.live_provider, pytest.mark.slow]


@pytest.mark.asyncio
async def test_speechkit_live_submit_poll_smoke() -> None:
    if os.getenv("MEDIA_LIVE") != "1":
        pytest.skip("Set MEDIA_LIVE=1 and real SPEECHKIT_* to run")
    if not os.getenv("SPEECHKIT_API_KEY"):
        pytest.skip("SPEECHKIT_API_KEY required")

    from pathlib import Path

    from src.application.transcription.dtos import TranscriptionSpec
    from src.application.transcription.types import TranscriptionProfile
    from src.infra.yandex_cloud.speechkit import SpeechKitConfig
    from src.infra.yandex_cloud.speechkit.asynchronous import SpeechKitAsyncSpeechRecognizer
    from tests.e2e.audio import build_pcm_wav
    from tests.support.clients.eventually import eventually

    tmp = Path(os.getenv("TMP", "/tmp")) / "live-speechkit.wav"
    tmp.write_bytes(build_pcm_wav(duration_ms=1000))
    recognizer = SpeechKitAsyncSpeechRecognizer(SpeechKitConfig())  # type: ignore[call-arg]
    try:
        spec = TranscriptionSpec(profile=TranscriptionProfile.ACCURATE, language="ru")
        recognizer.validate(spec, model="general")
        request_id = await recognizer.submit(tmp, spec, model="general")
        await eventually(lambda: recognizer.is_ready(request_id), lambda ready: ready is True, timeout=180)
        result = await recognizer.get_result(request_id, spec, duration_ms=1000)
        assert result.payload is not None
    finally:
        await recognizer.close()
        tmp.unlink(missing_ok=True)
