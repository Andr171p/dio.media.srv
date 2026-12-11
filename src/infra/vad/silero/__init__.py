from __future__ import annotations

import asyncio
from pathlib import Path

from .vad import SileroVad

_silero_vad: SileroVad | None = None
_detect_lock = asyncio.Lock()


def get_silero_vad() -> SileroVad:
    global _silero_vad  # noqa: PLW0603

    if _silero_vad is None:
        from .config import SileroVadConfig

        config = SileroVadConfig()  # type: ignore
        _silero_vad = SileroVad(config)

    return _silero_vad


class SileroVoiceActivityDetector:
    """Async adapter over process-lifetime ``SileroVad`` (lazy via ``get_silero_vad``).

    Concurrent ``detect`` calls are serialized: ONNX Runtime session is not assumed
    safe for overlapping ``run`` on one session from multiple threads.
    """

    # noinspection PyMethodMayBeStatic
    async def detect(self, audio: Path) -> tuple[int, ...]:
        async with _detect_lock:
            return await asyncio.to_thread(get_silero_vad().detect_boundaries, audio)


__all__ = ["SileroVad", "SileroVoiceActivityDetector", "get_silero_vad"]
