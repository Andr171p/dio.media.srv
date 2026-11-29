from typing import Protocol

from collections.abc import AsyncIterator
from dataclasses import dataclass

from src.domain.assets.security import SecurityVerdict


@dataclass(frozen=True, slots=True)
class ScanResult:
    verdict: SecurityVerdict
    scanner: str
    scanner_version: str
    signature: str | None = None


class MalwareScanner(Protocol):
    async def scan(self, stream: AsyncIterator[bytes], *, size_bytes: int) -> ScanResult: ...
