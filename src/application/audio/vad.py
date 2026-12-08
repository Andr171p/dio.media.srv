from typing import Protocol

from pathlib import Path


class VoiceActivityDetector(Protocol):
    async def detect(self, audio: Path) -> tuple[int, ...]:
        """определяет интервалы речевой активности."""
