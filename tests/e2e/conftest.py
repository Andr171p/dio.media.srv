from __future__ import annotations

from collections.abc import AsyncIterator, Iterator
from os import getenv

import httpx
import pytest

from tests.e2e.harness.env import E2E_PROVIDER_API_KEY, SIMULATOR_BASE_URL
from tests.e2e.harness.stack import DEFAULT_HOST, DEFAULT_PORT, ManagedStack, infra_available
from tests.support.clients.media import MediaClient
from tests.support.clients.simulator import SimulatorAdmin

pytestmark = [pytest.mark.e2e, pytest.mark.slow]


def _external_configured() -> bool:
    return bool(getenv("MEDIA_E2E_BASE_URL") and getenv("MEDIA_E2E_TOKEN"))


@pytest.fixture(scope="session")
def e2e_stack() -> Iterator[ManagedStack | None]:
    """Starts API + workers + relay + provider simulator when compose infra is up."""
    if _external_configured():
        yield None
        return

    if getenv("MEDIA_E2E_REQUIRE_EXTERNAL") == "1":
        pytest.skip("MEDIA_E2E_REQUIRE_EXTERNAL=1 but MEDIA_E2E_BASE_URL/TOKEN unset")

    if not infra_available():
        pytest.skip(
            "Compose infra not reachable (Postgres/Temporal/S3/RabbitMQ). "
            "Run `docker compose up -d` or set MEDIA_E2E_BASE_URL + MEDIA_E2E_TOKEN."
        )

    stack = ManagedStack(base_url=f"http://{DEFAULT_HOST}:{DEFAULT_PORT}")
    try:
        stack.start()
        yield stack
    finally:
        stack.stop()


@pytest.fixture
async def e2e_client(e2e_stack: ManagedStack | None) -> AsyncIterator[httpx.AsyncClient]:
    base_url = e2e_stack.base_url if e2e_stack is not None else getenv("MEDIA_E2E_BASE_URL", "")
    async with httpx.AsyncClient(base_url=base_url, timeout=120.0) as client:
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


@pytest.fixture
def media_client(e2e_client: httpx.AsyncClient, e2e_headers: dict[str, str]) -> MediaClient:
    return MediaClient(e2e_client, headers=e2e_headers)


@pytest.fixture
def simulator_admin(e2e_stack: ManagedStack | None) -> SimulatorAdmin:
    base = e2e_stack.simulator_url if e2e_stack is not None else getenv("MEDIA_E2E_SIMULATOR_URL", SIMULATOR_BASE_URL)
    return SimulatorAdmin(base, api_key=E2E_PROVIDER_API_KEY)


@pytest.fixture(autouse=True)
async def reset_simulator(simulator_admin: SimulatorAdmin, e2e_stack: ManagedStack | None):
    if e2e_stack is None:
        yield
        return
    await simulator_admin.reset()
    await simulator_admin.set_scenario()
    yield
    await simulator_admin.reset()
