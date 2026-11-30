from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta

from src.application.security.scanner import ScanResult
from src.domain.assets.security import SecurityReport, SecurityVerdict
from src.domain.assets.vo import BlobRef

from .assets import build_blob_ref

DEFAULT_SCANNER = "clamav"
DEFAULT_SCANNER_VERSION = "1.4.2"
DEFAULT_POLICY_VERSION = "v1"
DEFAULT_SHA256 = "a" * 64


def fixed_security_now() -> datetime:
    return datetime(2026, 6, 1, 12, 0, 0, tzinfo=UTC)


def build_security_policy(**overrides):
    from src.application.security.config import SecurityPolicyConfig

    return SecurityPolicyConfig(**overrides)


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


def build_security_report(
    *,
    blob: BlobRef | None = None,
    verdict: SecurityVerdict = SecurityVerdict.CLEAN,
    scanner: str = DEFAULT_SCANNER,
    scanner_version: str = DEFAULT_SCANNER_VERSION,
    policy_version: str = DEFAULT_POLICY_VERSION,
    scanned_at: datetime | None = None,
    signature_database_at: datetime | None = None,
    scanned_bytes: int = 1024,
    signature: str | None = None,
    sha256: str | None = DEFAULT_SHA256,
    now: datetime | None = None,
) -> SecurityReport:
    now = now or fixed_security_now()
    scanned_at = scanned_at if scanned_at is not None else now
    if signature_database_at is None and verdict is SecurityVerdict.CLEAN:
        signature_database_at = now - timedelta(hours=1)

    return SecurityReport(
        blob=blob or build_blob_ref(),
        verdict=verdict,
        scanner=scanner,
        scanner_version=scanner_version,
        policy_version=policy_version,
        scanned_at=scanned_at,
        signature_database_at=signature_database_at,
        scanned_bytes=scanned_bytes,
        signature=signature,
        sha256=sha256,
    )
