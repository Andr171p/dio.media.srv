from __future__ import annotations

from collections.abc import AsyncIterator, Iterator
from os import getenv

import httpx
import pytest

from tests.e2e.harness.stack import DEFAULT_HOST, DEFAULT_PORT, ManagedStack, infra_available

pytestmark = [pytest.mark.e2e, pytest.mark.slow]


def _external_configured() -> bool:
    return bool(getenv("MEDIA_E2E_BASE_URL") and getenv("MEDIA_E2E_TOKEN"))


@pytest.fixture(scope="session")
def e2e_stack() -> Iterator[ManagedStack | None]:
    """Starts API + workers + outbox relay when compose infra is up.

    Set ``MEDIA_E2E_BASE_URL`` + ``MEDIA_E2E_TOKEN`` to use an already-running stack
    instead (fixture yields ``None`` and ``e2e_client`` reads env).
    """
    if _external_configured():
        yield None
        return

    if getenv("MEDIA_E2E_REQUIRE_EXTERNAL") == "1":
        pytest.skip("MEDIA_E2E_REQUIRE_EXTERNAL=1 but MEDIA_E2E_BASE_URL/TOKEN unset")

    if not infra_available():
        pytest.skip(
            "Compose infra not reachable (Postgres/Temporal/S3). "
            "Run `docker compose up -d` or set MEDIA_E2E_BASE_URL + MEDIA_E2E_TOKEN."
        )

    stack = ManagedStack(base_url=f"http://{DEFAULT_HOST}:{DEFAULT_PORT}")
    stack.start()
    try:
        yield stack
    finally:
        stack.stop()


@pytest.fixture
async def e2e_client(e2e_stack: ManagedStack | None) -> AsyncIterator[httpx.AsyncClient]:
    if e2e_stack is not None:
        base_url = e2e_stack.base_url
    else:
        base_url = getenv("MEDIA_E2E_BASE_URL", "")
    async with httpx.AsyncClient(base_url=base_url, timeout=60.0) as client:
        yield client


@pytest.fixture
def e2e_headers(e2e_stack: ManagedStack | None) -> dict[str, str]:
    if e2e_stack is not None:
        return e2e_stack.headers
    return {
        "Authorization": f"Bearer {getenv('MEDIA_E2E_TOKEN')}",
        "X-Media-Namespace": getenv("MEDIA_E2E_NAMESPACE", "e2e"),
        "Content-Type": "application/json",
    }
