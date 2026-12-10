from __future__ import annotations

from collections.abc import AsyncIterator

import pytest
from temporalio.testing import WorkflowEnvironment

from src.application.uploads.config import MiB, UploadConfig
from tests.support.fakes.security import FakeMalwareScanner

pytestmark = [pytest.mark.integration, pytest.mark.e2e]


@pytest.fixture
async def temporal_env() -> AsyncIterator[WorkflowEnvironment]:
    env = await WorkflowEnvironment.start_time_skipping()
    try:
        yield env
    finally:
        await env.shutdown()


@pytest.fixture
def upload_config() -> UploadConfig:
    """Small files stay single-upload; multipart starts at 5 MiB."""
    return UploadConfig(
        max_size_bytes=100 * MiB,
        multipart_threshold_bytes=5 * MiB,
        multipart_part_size_bytes=5 * MiB,
    )


@pytest.fixture
def clean_scanner() -> FakeMalwareScanner:
    return FakeMalwareScanner()
