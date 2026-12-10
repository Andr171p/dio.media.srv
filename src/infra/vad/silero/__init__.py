from __future__ import annotations

import asyncio
from pathlib import Path

from .vad import SileroVad

_silero_vad: SileroVad | None = None


def get_silero_vad() -> SileroVad:
    global _silero_vad  # noqa: PLW0603

    if _silero_vad is None:
        from .config import SileroVadConfig

        config = SileroVadConfig()  # type: ignore
        _silero_vad = SileroVad(config)

    return _silero_vad


class SileroVoiceActivityDetector:
    """Async adapter over process-lifetime ``SileroVad`` (lazy via ``get_silero_vad``)."""

    # noinspection PyMethodMayBeStatic
    async def detect(self, audio: Path) -> tuple[int, ...]:
        return await asyncio.to_thread(get_silero_vad().detect_boundaries, audio)


__all__ = ["SileroVad", "SileroVoiceActivityDetector", "get_silero_vad"]
