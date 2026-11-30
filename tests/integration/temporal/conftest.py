from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import AsyncExitStack, asynccontextmanager

import pytest
from temporalio.client import Client
from temporalio.testing import WorkflowEnvironment
from temporalio.worker import Worker

from src.infra.temporal.queues import CORE_QUEUE, SECURITY_QUEUE, STORAGE_QUEUE

pytestmark = pytest.mark.integration


@pytest.fixture
async def temporal_env() -> AsyncIterator[WorkflowEnvironment]:
    env = await WorkflowEnvironment.start_time_skipping()
    try:
        yield env
    finally:
        await env.shutdown()


@pytest.fixture
def temporal_client(temporal_env: WorkflowEnvironment) -> Client:
    return temporal_env.client


@asynccontextmanager
async def run_with_workers(
    env: WorkflowEnvironment,
    *,
    workflows: list,
    core_activities: list | None = None,
    storage_activities: list | None = None,
    security_activities: list | None = None,
):
    async with AsyncExitStack() as stack:
        await stack.enter_async_context(
            Worker(
                env.client,
                task_queue=CORE_QUEUE,
                workflows=workflows,
                activities=core_activities or [],
            ),
        )
        if storage_activities is not None:
            await stack.enter_async_context(
                Worker(env.client, task_queue=STORAGE_QUEUE, activities=storage_activities),
            )
        if security_activities is not None:
            await stack.enter_async_context(
                Worker(env.client, task_queue=SECURITY_QUEUE, activities=security_activities),
            )
        yield
