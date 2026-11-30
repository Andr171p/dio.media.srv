import asyncio
from dataclasses import replace

import pytest
from temporalio import activity
from temporalio.client import WorkflowFailureError
from temporalio.exceptions import CancelledError

from src.application.ingestion.dtos import ScanTarget
from src.domain.assets.security import SecurityVerdict
from src.infra.temporal.contracts import (
    AcceptanceResult,
    FinalizationResult,
    IngestionInput,
    IngestionStage,
    ScanOutcome,
)
from src.infra.temporal.names import ActivityName
from src.infra.temporal.queues import CORE_QUEUE
from src.infra.temporal.workflows import AssetIngestionWorkflow
from tests.integration.temporal.conftest import run_with_workers
from tests.integration.temporal.fakes import (
    IngestionFakes,
    build_clean_report,
    non_retryable_finalization_error,
    retryable_storage_error,
)

pytestmark = pytest.mark.integration


def _split(fakes: IngestionFakes) -> tuple[list, list, list]:
    finalize, accept, scan, apply, record = fakes.activities()
    return [accept, apply, record], [finalize], [scan]


async def _execute(env, fakes: IngestionFakes, *, workflow_id: str | None = None) -> None:
    core, storage, security = _split(fakes)
    async with run_with_workers(
        env,
        workflows=[AssetIngestionWorkflow],
        core_activities=core,
        storage_activities=storage,
        security_activities=security,
    ):
        await env.client.execute_workflow(
            AssetIngestionWorkflow.run,
            IngestionInput(upload_id=fakes.upload_id),
            id=workflow_id or f"media:ingestion:{fakes.upload_id}:0",
            task_queue=CORE_QUEUE,
        )


@pytest.mark.asyncio
async def test_ingestion_happy_path(temporal_env):
    fakes = IngestionFakes()
    await _execute(temporal_env, fakes)

    assert len(fakes.finalize_calls) == 1
    assert len(fakes.accept_calls) == 1
    assert len(fakes.scan_calls) == 1
    assert len(fakes.apply_calls) == 1
    assert fakes.failure_calls == []
    assert fakes.apply_calls[0].report.verdict is SecurityVerdict.CLEAN


@pytest.mark.asyncio
async def test_finalization_skip_stops_pipeline(temporal_env):
    fakes = IngestionFakes(finalize_result=FinalizationResult())
    await _execute(temporal_env, fakes)

    assert fakes.finalize_calls
    assert fakes.accept_calls == []
    assert fakes.scan_calls == []
    assert fakes.apply_calls == []


@pytest.mark.asyncio
async def test_acceptance_skip_stops_before_scan(temporal_env):
    fakes = IngestionFakes(accept_result=AcceptanceResult())
    await _execute(temporal_env, fakes)

    assert fakes.accept_calls
    assert fakes.scan_calls == []
    assert fakes.apply_calls == []


@pytest.mark.asyncio
async def test_scan_without_report_skips_publication(temporal_env):
    fakes = IngestionFakes(scan_result=ScanOutcome())
    await _execute(temporal_env, fakes)

    assert fakes.scan_calls
    assert fakes.apply_calls == []


@pytest.mark.asyncio
async def test_infected_report_is_applied(temporal_env):
    fakes = IngestionFakes()
    infected = replace(
        build_clean_report(blob=fakes.blob, size_bytes=fakes.size_bytes),
        verdict=SecurityVerdict.INFECTED,
        sha256=None,
        signature="Eicar-Test-Signature",
    )
    fakes.scan_result = ScanOutcome(report=infected)

    await _execute(temporal_env, fakes)

    assert fakes.apply_calls[0].report.verdict is SecurityVerdict.INFECTED


@pytest.mark.asyncio
async def test_unscannable_report_is_applied(temporal_env):
    fakes = IngestionFakes()
    unscannable = replace(
        build_clean_report(blob=fakes.blob, size_bytes=fakes.size_bytes),
        verdict=SecurityVerdict.UNSCANNABLE,
        sha256=None,
        signature="Heuristics.Limits.Exceeded",
    )
    fakes.scan_result = ScanOutcome(report=unscannable)

    await _execute(temporal_env, fakes)

    assert fakes.apply_calls[0].report.verdict is SecurityVerdict.UNSCANNABLE


@pytest.mark.asyncio
async def test_storage_failure_retries_only_finalize(temporal_env):
    fakes = IngestionFakes(finalize_errors=[retryable_storage_error()])
    await _execute(temporal_env, fakes)

    assert len(fakes.finalize_calls) == 2
    assert len(fakes.accept_calls) == 1
    assert fakes.failure_calls == []


@pytest.mark.asyncio
async def test_non_retryable_finalization_records_failure_and_skips_scan(temporal_env):
    fakes = IngestionFakes(finalize_errors=[non_retryable_finalization_error()])

    with pytest.raises(WorkflowFailureError):
        await _execute(temporal_env, fakes)

    assert fakes.scan_calls == []
    assert fakes.apply_calls == []
    assert len(fakes.failure_calls) == 1
    assert fakes.failure_calls[0].stage is IngestionStage.FINALIZATION
    assert fakes.failure_calls[0].error_type == "UploadSizeMismatch"


@pytest.mark.asyncio
async def test_scanner_unavailable_retries_without_re_finalizing(temporal_env):
    fakes = IngestionFakes()
    attempts = {"n": 0}
    finalize, accept, _scan, apply, record = fakes.activities()

    @activity.defn(name=ActivityName.SCAN_ASSET)
    async def flaky_scan(target: ScanTarget) -> ScanOutcome:
        fakes.scan_calls.append(target)
        attempts["n"] += 1
        if attempts["n"] == 1:
            raise retryable_storage_error("scanner unavailable")
        assert fakes.scan_result is not None
        return fakes.scan_result

    async with run_with_workers(
        temporal_env,
        workflows=[AssetIngestionWorkflow],
        core_activities=[accept, apply, record],
        storage_activities=[finalize],
        security_activities=[flaky_scan],
    ):
        await temporal_env.client.execute_workflow(
            AssetIngestionWorkflow.run,
            IngestionInput(upload_id=fakes.upload_id),
            id=f"media:ingestion:{fakes.upload_id}:scan-retry",
            task_queue=CORE_QUEUE,
        )

    assert len(fakes.finalize_calls) == 1
    assert attempts["n"] == 2
    assert len(fakes.apply_calls) == 1


@pytest.mark.asyncio
async def test_workflow_cancellation_does_not_record_failure(temporal_env):
    fakes = IngestionFakes(hang_on="finalize")
    core, storage, security = _split(fakes)

    async with run_with_workers(
        temporal_env,
        workflows=[AssetIngestionWorkflow],
        core_activities=core,
        storage_activities=storage,
        security_activities=security,
    ):
        handle = await temporal_env.client.start_workflow(
            AssetIngestionWorkflow.run,
            IngestionInput(upload_id=fakes.upload_id),
            id=f"media:ingestion:{fakes.upload_id}:cancel",
            task_queue=CORE_QUEUE,
        )
        for _ in range(100):
            if fakes.finalize_calls:
                break
            await asyncio.sleep(0.05)
        assert fakes.finalize_calls

        await handle.cancel()
        with pytest.raises(WorkflowFailureError) as exc_info:
            await handle.result()

        cause = exc_info.value.cause
        assert isinstance(cause, CancelledError) or "Cancelled" in type(cause).__name__
        assert fakes.failure_calls == []
        fakes.release()
