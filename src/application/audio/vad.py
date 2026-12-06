from typing import Protocol

from pathlib import Path

from .dtos import SpeechInterval


class VoiceActivityDetector(Protocol):
    async def detect(self, audio: Path) -> tuple[SpeechInterval, ...]:
        """определяет интервалы речевой активности."""
