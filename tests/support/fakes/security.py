from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta

from src.application.security.scanner import ScanResult
from src.domain.assets.security import SecurityVerdict

from tests.support.factories.security import DEFAULT_SCANNER, DEFAULT_SCANNER_VERSION


class FakeMalwareScanner:
    """In-process MalwareScanner for integration tests (no ClamAV container)."""

    def __init__(
        self,
        *,
        verdict: SecurityVerdict = SecurityVerdict.CLEAN,
        signature: str | None = None,
        scanner: str = DEFAULT_SCANNER,
        scanner_version: str = DEFAULT_SCANNER_VERSION,
        signature_database_at: datetime | None = None,
    ) -> None:
        self.verdict = verdict
        self.signature = signature
        self.scanner = scanner
        self.scanner_version = scanner_version
        self.signature_database_at = signature_database_at
        self.calls = 0

    async def scan(self, stream: AsyncIterator[bytes], *, size_bytes: int) -> ScanResult:
        self.calls += 1
        scanned = 0
        async for chunk in stream:
            scanned += len(chunk)
        database_at = self.signature_database_at or (datetime.now(UTC) - timedelta(hours=1))
        return ScanResult(
            verdict=self.verdict,
            scanner=self.scanner,
            scanner_version=self.scanner_version,
            signature_database_at=database_at,
            scanned_bytes=scanned if scanned else size_bytes,
            signature=self.signature,
        )
