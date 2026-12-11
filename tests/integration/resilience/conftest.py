from __future__ import annotations

from collections.abc import AsyncIterator

import pytest
from temporalio.testing import WorkflowEnvironment

from tests.support.fakes.security import FakeMalwareScanner

pytestmark = [pytest.mark.integration, pytest.mark.resilience]


@pytest.fixture
async def temporal_env() -> AsyncIterator[WorkflowEnvironment]:
    env = await WorkflowEnvironment.start_time_skipping()
    try:
        yield env
    finally:
        await env.shutdown()


@pytest.fixture
def clean_scanner() -> FakeMalwareScanner:
    return FakeMalwareScanner()
