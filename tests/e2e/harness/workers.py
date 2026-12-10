"""Temporal workers for managed E2E with an in-process content-aware fake scanner.

Real ClamAV is optional for local E2E; EICAR-like payloads are rejected by the fake.
"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta

from tests.e2e.harness.env import apply_e2e_env
from tests.e2e.harness.magic_stub import ensure_libmagic

apply_e2e_env()
ensure_libmagic()

from src.application.security.scanner import ScanResult  # noqa: E402
from src.bootstrap.workers import run_media_workers  # noqa: E402
from src.domain.assets.security import SecurityVerdict  # noqa: E402
from src.infra.temporal.activities import security as security_activities  # noqa: E402
from src.infra.temporal.client import connect  # noqa: E402
from src.infra.temporal.config import TemporalConfig  # noqa: E402
from src.infra.temporal.dependencies import media as media_deps  # noqa: E402
from tests.support.factories.security import DEFAULT_SCANNER, DEFAULT_SCANNER_VERSION  # noqa: E402

EICAR_MARKER = b"EICAR-STANDARD-ANTIVIRUS-TEST-FILE"


class E2EMalwareScanner:
    def __init__(self) -> None:
        self.calls = 0

    async def scan(self, stream: AsyncIterator[bytes], *, size_bytes: int) -> ScanResult:
        self.calls += 1
        payload = b"".join([chunk async for chunk in stream])
        infected = EICAR_MARKER in payload
        return ScanResult(
            verdict=SecurityVerdict.INFECTED if infected else SecurityVerdict.CLEAN,
            scanner=DEFAULT_SCANNER,
            scanner_version=DEFAULT_SCANNER_VERSION,
            signature_database_at=datetime.now(UTC) - timedelta(hours=1),
            scanned_bytes=len(payload) or size_bytes,
            signature="Eicar-Test-Signature" if infected else None,
        )


async def _run() -> None:
    scanner = E2EMalwareScanner()
    media_deps.scanner = scanner
    security_activities.scanner = scanner

    client = await connect(TemporalConfig())
    await run_media_workers(client)


def main() -> None:
    asyncio.run(_run())


if __name__ == "__main__":
    main()
