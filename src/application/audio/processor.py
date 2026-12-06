from typing import Protocol

from pathlib import Path

from .dtos import AudioChunk, AudioInfo


class AudioProcessor(Protocol):
    async def probe(self, source: Path) -> AudioInfo: ...

    async def normalize(
        self,
        source: Path,
        target: Path,
        *,
        sample_rate: int = 16_000,
        channels: int | None = None,
    ) -> None: ...

    async def extract(self, source: Path, target: Path, chunk: AudioChunk) -> None: ...
