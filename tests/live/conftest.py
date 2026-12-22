"""Live-provider fixtures: real AI Tunnel / SpeechKit, gated by MEDIA_LIVE=1."""

from __future__ import annotations

from collections.abc import AsyncIterator, Iterator
from os import environ, getenv

import httpx
import pytest

from tests.e2e.harness.stack import DEFAULT_HOST, DEFAULT_PORT, ManagedStack, infra_available
from tests.support.clients.media import MediaClient

pytestmark = [pytest.mark.live_provider, pytest.mark.slow]


def _live_enabled() -> bool:
    return getenv("MEDIA_LIVE") == "1"


def _require_live_credentials() -> None:
    missing = [name for name in ("AITUNNEL_API_KEY", "SPEECHKIT_API_KEY", "SPEECHKIT_FOLDER_ID") if not getenv(name)]
    if missing:
        pytest.skip(f"Missing live credentials: {', '.join(missing)}")


@pytest.fixture(scope="session")
def live_stack() -> Iterator[ManagedStack]:
    """API + workers against real providers. Skipped unless MEDIA_LIVE=1."""
    if not _live_enabled():
        pytest.skip("Set MEDIA_LIVE=1 and real AITUNNEL_*/SPEECHKIT_* to run live tests")

    # Load .env into the parent process before credential checks / child spawn.
    from tests.e2e.harness.env import apply_e2e_env

    apply_e2e_env(providers="live")
    _require_live_credentials()
    if not (getenv("YANDEX_OCR_API_KEY") and getenv("YANDEX_OCR_FOLDER_ID")):
        # Worker ocr-cloud не стартует без ключей Yandex OCR; тесты, которым он нужен, skip сами.
        environ.setdefault("MEDIA_E2E_OCR_CLOUD_REPLICAS", "0")

    if not infra_available():
        pytest.skip("Compose infra not reachable (Postgres/Temporal/S3). Run `docker compose up -d`.")

    stack = ManagedStack(
        base_url=f"http://{DEFAULT_HOST}:{DEFAULT_PORT}",
        namespace="live",
        providers="live",
    )
    try:
        stack.start()
        yield stack
    finally:
        stack.stop()


@pytest.fixture
async def live_client(live_stack: ManagedStack) -> AsyncIterator[httpx.AsyncClient]:
    async with httpx.AsyncClient(base_url=live_stack.base_url, timeout=180.0) as client:
        yield client


@pytest.fixture
def live_headers(live_stack: ManagedStack) -> dict[str, str]:
    return live_stack.headers


@pytest.fixture
def media_client(live_client: httpx.AsyncClient, live_headers: dict[str, str]) -> MediaClient:
    return MediaClient(live_client, headers=live_headers)
