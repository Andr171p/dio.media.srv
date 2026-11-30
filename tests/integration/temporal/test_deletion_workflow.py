from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest
from temporalio.client import WorkflowFailureError

from src.application.deletion.dtos import DeletionPlan
from src.infra.temporal.queues import CORE_QUEUE
from src.infra.temporal.workflows import AssetDeletionWorkflow
from tests.integration.temporal.conftest import run_with_workers
from tests.integration.temporal.fakes import DeletionFakes, retryable_storage_error

pytestmark = pytest.mark.integration


def _split(fakes: DeletionFakes) -> tuple[list, list]:
    prepare, delete_objects, complete = fakes.activities()
    return [prepare, complete], [delete_objects]


async def _execute(env, fakes: DeletionFakes, *, workflow_id: str | None = None) -> None:
    core, storage = _split(fakes)
    async with run_with_workers(
        env,
        workflows=[AssetDeletionWorkflow],
        core_activities=core,
        storage_activities=storage,
    ):
        await env.client.execute_workflow(
            AssetDeletionWorkflow.run,
            fakes.asset_id,
            id=workflow_id or f"media:deletion:{fakes.asset_id}:0",
            task_queue=CORE_QUEUE,
        )


def _history_has_timer(history) -> bool:
    return any(event.HasField("timer_started_event_attributes") for event in history.events)


@pytest.mark.asyncio
async def test_deletion_happy_path(temporal_env):
    fakes = DeletionFakes()
    await _execute(temporal_env, fakes)

    assert fakes.prepare_calls == [fakes.asset_id]
    assert len(fakes.delete_calls) == 1
    assert fakes.complete_calls == [fakes.asset_id]


@pytest.mark.asyncio
async def test_already_deleted_skips_cleanup(temporal_env):
    asset_id = uuid4()
    fakes = DeletionFakes(
        asset_id=asset_id,
        plan=DeletionPlan(
            asset_id=asset_id,
            cleanup_not_before=datetime.now(UTC),
            already_deleted=True,
        ),
    )
    await _execute(temporal_env, fakes)

    assert fakes.prepare_calls
    assert fakes.delete_calls == []
    assert fakes.complete_calls == []


@pytest.mark.asyncio
async def test_cleanup_window_in_future_uses_durable_timer(temporal_env):
    asset_id = uuid4()
    fakes = DeletionFakes(
        asset_id=asset_id,
        plan=DeletionPlan(
            asset_id=asset_id,
            cleanup_not_before=datetime.now(UTC) + timedelta(hours=1),
            storage_keys=("key",),
        ),
    )
    core, storage = _split(fakes)

    async with run_with_workers(
        temporal_env,
        workflows=[AssetDeletionWorkflow],
        core_activities=core,
        storage_activities=storage,
    ):
        handle = await temporal_env.client.start_workflow(
            AssetDeletionWorkflow.run,
            asset_id,
            id=f"media:deletion:{asset_id}:timer",
            task_queue=CORE_QUEUE,
        )
        await handle.result()
        history = await handle.fetch_history()

    assert _history_has_timer(history)
    assert fakes.delete_calls
    assert fakes.complete_calls


@pytest.mark.asyncio
async def test_cleanup_window_already_passed_starts_immediately(temporal_env):
    asset_id = uuid4()
    fakes = DeletionFakes(
        asset_id=asset_id,
        plan=DeletionPlan(
            asset_id=asset_id,
            cleanup_not_before=datetime.now(UTC) - timedelta(minutes=5),
            storage_keys=("key",),
        ),
    )
    core, storage = _split(fakes)

    async with run_with_workers(
        temporal_env,
        workflows=[AssetDeletionWorkflow],
        core_activities=core,
        storage_activities=storage,
    ):
        handle = await temporal_env.client.start_workflow(
            AssetDeletionWorkflow.run,
            asset_id,
            id=f"media:deletion:{asset_id}:due",
            task_queue=CORE_QUEUE,
        )
        await handle.result()
        history = await handle.fetch_history()

    assert not _history_has_timer(history)
    assert fakes.delete_calls
    assert fakes.complete_calls


@pytest.mark.asyncio
async def test_storage_temporary_failure_retries_delete(temporal_env):
    fakes = DeletionFakes(delete_errors=[retryable_storage_error()])
    await _execute(temporal_env, fakes)

    assert len(fakes.delete_calls) == 2
    assert fakes.complete_calls == [fakes.asset_id]


@pytest.mark.asyncio
async def test_permanent_storage_failure_does_not_complete(temporal_env):
    from temporalio.exceptions import ApplicationError

    fakes = DeletionFakes(
        delete_errors=[ApplicationError("access denied", type="AccessDenied", non_retryable=True)],
    )

    with pytest.raises(WorkflowFailureError):
        await _execute(temporal_env, fakes)

    assert fakes.delete_calls
    assert fakes.complete_calls == []
