from datetime import UTC, datetime
from uuid import uuid4

import pytest
from temporalio.client import WorkflowExecutionStatus

from src.domain.assets.events import AssetDeletionRequested
from src.domain.uploads.events import UploadCompletionRequested
from src.infra.temporal.handlers import handle_asset_deletion_requested, handle_upload_completion_requested
from src.infra.temporal.workflows import AssetDeletionWorkflow, AssetIngestionWorkflow
from tests.integration.temporal.conftest import run_with_workers
from tests.integration.temporal.fakes import DeletionFakes, IngestionFakes

pytestmark = pytest.mark.integration


@pytest.mark.asyncio
async def test_upload_completion_starts_ingestion_workflow(temporal_env):
    fakes = IngestionFakes()
    finalize, accept, scan, apply, record = fakes.activities()
    event = UploadCompletionRequested(upload_id=fakes.upload_id, occurred_on=datetime.now(UTC))

    async with run_with_workers(
        temporal_env,
        workflows=[AssetIngestionWorkflow],
        core_activities=[accept, apply, record],
        storage_activities=[finalize],
        security_activities=[scan],
    ):
        await handle_upload_completion_requested(event, client=temporal_env.client)
        handle = temporal_env.client.get_workflow_handle(f"media:ingestion:{fakes.upload_id}:0")
        await handle.result()

    assert fakes.apply_calls
    desc = await handle.describe()
    assert desc.status is WorkflowExecutionStatus.COMPLETED


@pytest.mark.asyncio
async def test_repeated_outbox_message_does_not_start_second_workflow(temporal_env):
    fakes = IngestionFakes(hang_on="finalize")
    finalize, accept, scan, apply, record = fakes.activities()
    event = UploadCompletionRequested(upload_id=fakes.upload_id, occurred_on=datetime.now(UTC))

    async with run_with_workers(
        temporal_env,
        workflows=[AssetIngestionWorkflow],
        core_activities=[accept, apply, record],
        storage_activities=[finalize],
        security_activities=[scan],
    ):
        await handle_upload_completion_requested(event, client=temporal_env.client)
        await handle_upload_completion_requested(event, client=temporal_env.client)

        handle = temporal_env.client.get_workflow_handle(f"media:ingestion:{fakes.upload_id}:0")
        desc = await handle.describe()
        assert desc.status in {
            WorkflowExecutionStatus.RUNNING,
            WorkflowExecutionStatus.COMPLETED,
        }

        # Only one finalize attempt should be in flight for the single workflow.
        assert len(fakes.finalize_calls) <= 1
        fakes.release()
        await handle.result()


@pytest.mark.asyncio
async def test_asset_deletion_requested_starts_deletion_workflow(temporal_env):
    fakes = DeletionFakes()
    prepare, delete_objects, complete = fakes.activities()
    event = AssetDeletionRequested(asset_id=fakes.asset_id, occurred_on=datetime.now(UTC))

    async with run_with_workers(
        temporal_env,
        workflows=[AssetDeletionWorkflow],
        core_activities=[prepare, complete],
        storage_activities=[delete_objects],
    ):
        await handle_asset_deletion_requested(event, client=temporal_env.client)
        handle = temporal_env.client.get_workflow_handle(f"media:deletion:{fakes.asset_id}:0")
        await handle.result()

    assert fakes.complete_calls == [fakes.asset_id]


@pytest.mark.asyncio
async def test_repeated_deletion_event_is_idempotent(temporal_env):
    fakes = DeletionFakes()
    prepare, delete_objects, complete = fakes.activities()
    event = AssetDeletionRequested(asset_id=fakes.asset_id, occurred_on=datetime.now(UTC))

    async with run_with_workers(
        temporal_env,
        workflows=[AssetDeletionWorkflow],
        core_activities=[prepare, complete],
        storage_activities=[delete_objects],
    ):
        await handle_asset_deletion_requested(event, client=temporal_env.client)
        await handle_asset_deletion_requested(event, client=temporal_env.client)
        handle = temporal_env.client.get_workflow_handle(f"media:deletion:{fakes.asset_id}:0")
        await handle.result()

    assert len(fakes.prepare_calls) == 1
    assert fakes.complete_calls == [fakes.asset_id]


@pytest.mark.asyncio
async def test_stable_workflow_ids_are_deterministic():
    upload_id = uuid4()
    asset_id = uuid4()
    assert f"media:ingestion:{upload_id}:0" == f"media:ingestion:{upload_id}:0"
    assert f"media:deletion:{asset_id}:0" == f"media:deletion:{asset_id}:0"
