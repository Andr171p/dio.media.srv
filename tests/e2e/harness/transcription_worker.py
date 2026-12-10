"""Transcription Temporal worker for managed E2E with stubbed VAD.

Production worker requires ``SILERO_VAD_MODEL_PATH``; managed e2e uses a
passthrough VAD so CI/local stacks do not need the ONNX weights.
"""

from __future__ import annotations

import asyncio

from tests.e2e.harness.env import apply_e2e_env

apply_e2e_env()


async def _run() -> None:
    from src.bootstrap.workers.transcription import run_transcription_worker
    from src.infra.temporal.client import connect
    from src.infra.temporal.config import TemporalConfig
    from src.infra.vad import silero as silero_mod
    from tests.e2e.harness.vad_stub import AlwaysSpeechVad

    # Managed e2e: no Silero ONNX weights; deps construct SileroVoiceActivityDetector().
    silero_mod.SileroVoiceActivityDetector = AlwaysSpeechVad  # type: ignore[misc,assignment]

    client = await connect(TemporalConfig())
    await run_transcription_worker(client)


def main() -> None:
    asyncio.run(_run())


if __name__ == "__main__":
    main()
