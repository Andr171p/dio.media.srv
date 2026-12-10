"""VAD stub for managed E2E (no Silero ONNX model required)."""

from __future__ import annotations

from pathlib import Path


class AlwaysSpeechVad:
    """Returns no pause boundaries → planner falls back to fixed windows."""

    async def detect(self, audio: Path) -> tuple[int, ...]:
        _ = audio
        return ()
