"""Local HTTP simulator for Vision application integration tests."""

import asyncio
import socket
from collections.abc import AsyncIterator
from uuid import uuid4

import pytest
import uvicorn
from ddf.infra.s3 import S3Client
from pydantic import SecretStr
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from src.application.vision.config import VisionConfig
from src.infra.providers.aitunnel import AiTunnelConfig
from src.infra.providers.aitunnel import AiTunnelImageAnalyzer
from tests.integration.vision.harness import VisionHarness
from tests.support.clients.eventually import eventually
from tests.support.clients.simulator import SimulatorAdmin
from tests.support.provider_simulator.app import app


@pytest.fixture(scope="module")
async def simulator_url() -> AsyncIterator[str]:
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        url = f"http://127.0.0.1:{listener.getsockname()[1]}"
        server = uvicorn.Server(uvicorn.Config(app, log_level="warning", access_log=False))
        task = asyncio.create_task(server.serve(sockets=[listener]))

        async def running() -> bool:
            if task.done():
                await task
                raise RuntimeError("Vision simulator exited during startup")
            return server.started

        try:
            await eventually(running, bool, timeout=10)
            yield url
        finally:
            server.should_exit = True
            await task


@pytest.fixture
async def vision_harness(
    database: async_sessionmaker[AsyncSession],
    s3_client: S3Client,
    simulator_url: str,
) -> AsyncIterator[VisionHarness]:
    key = f"vision-test-{uuid4()}"
    admin = SimulatorAdmin(simulator_url, api_key=key)
    config = AiTunnelConfig(api_key=SecretStr(key), base_url=f"{simulator_url}/v1", timeout=10)
    analyzer = AiTunnelImageAnalyzer(config)
    try:
        yield VisionHarness(database, s3_client, analyzer, admin, VisionConfig())
    finally:
        await analyzer.close()
        await admin.reset()
        await s3_client.close()
