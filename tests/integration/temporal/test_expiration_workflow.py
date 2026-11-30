import pytest

from src.infra.temporal.contracts import ExpirationInput
from src.infra.temporal.queues import CORE_QUEUE
from src.infra.temporal.workflows import ExpireUploadsWorkflow
from tests.integration.temporal.conftest import run_with_workers
from tests.integration.temporal.fakes import ExpirationFakes, retryable_storage_error

pytestmark = pytest.mark.integration


async def _execute(env, fakes: ExpirationFakes, request: ExpirationInput, *, workflow_id: str) -> None:
    async with run_with_workers(
        env,
        workflows=[ExpireUploadsWorkflow],
        core_activities=fakes.activities(),
    ):
        await env.client.execute_workflow(
            ExpireUploadsWorkflow.run,
            request,
            id=workflow_id,
            task_queue=CORE_QUEUE,
        )


@pytest.mark.asyncio
async def test_no_expired_sessions_runs_one_activity(temporal_env):
    fakes = ExpirationFakes(results=[0])
    await _execute(
        temporal_env,
        fakes,
        ExpirationInput(batch_size=100, max_batches=5),
        workflow_id="media:expiration:empty",
    )

    assert fakes.calls == [100]


@pytest.mark.asyncio
async def test_partial_batch_stops_workflow(temporal_env):
    fakes = ExpirationFakes(results=[40])
    await _execute(
        temporal_env,
        fakes,
        ExpirationInput(batch_size=100, max_batches=5),
        workflow_id="media:expiration:partial",
    )

    assert fakes.calls == [100]


@pytest.mark.asyncio
async def test_full_batches_continue_until_partial(temporal_env):
    fakes = ExpirationFakes(results=[100, 100, 12])
    await _execute(
        temporal_env,
        fakes,
        ExpirationInput(batch_size=100, max_batches=10),
        workflow_id="media:expiration:multi",
    )

    assert fakes.calls == [100, 100, 100]


@pytest.mark.asyncio
async def test_max_batches_cap(temporal_env):
    fakes = ExpirationFakes(results=[100, 100, 100, 100])
    await _execute(
        temporal_env,
        fakes,
        ExpirationInput(batch_size=100, max_batches=3),
        workflow_id="media:expiration:cap",
    )

    assert fakes.calls == [100, 100, 100]


@pytest.mark.asyncio
async def test_temporary_db_failure_retries_batch(temporal_env):
    fakes = ExpirationFakes(results=[0], errors=[retryable_storage_error("db down")])
    await _execute(
        temporal_env,
        fakes,
        ExpirationInput(batch_size=50, max_batches=2),
        workflow_id="media:expiration:retry",
    )

    assert fakes.calls == [50, 50]
