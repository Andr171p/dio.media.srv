from typing import Protocol

from collections.abc import AsyncIterator
from dataclasses import dataclass
from datetime import datetime

from src.domain.assets.security import SecurityVerdict


@dataclass(frozen=True, slots=True)
class ScanResult:
    verdict: SecurityVerdict
    scanner: str
    scanner_version: str
    signature_database_at: datetime | None = None
    scanned_bytes: int = 0
    signature: str | None = None


class MalwareScanner(Protocol):
    async def scan(self, stream: AsyncIterator[bytes], *, size_bytes: int) -> ScanResult: ...
