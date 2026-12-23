"""Ядро оркестрации processing логики. Отвечает за масштабируемость остальных операций."""

import asyncio
from collections.abc import Awaitable, Callable, Sequence
from datetime import timedelta
from uuid import UUID

from temporalio import workflow
from temporalio.exceptions import ActivityError, ApplicationError, is_cancelled_exception

with workflow.unsafe.imports_passed_through():
    from src.application.ingestion.dtos import ScanTarget
    from src.domain.processing import ProcessingStatus
    from src.domain.processing.types import JsonObject
    from src.infra.temporal.contracts import (
        ApplySecurityReportInput,
        ArtifactStageSpec,
        CompleteProcessingInput,
        ScanOutcome,
        StageArtifactInput,
        StagedArtifact,
    )
    from src.infra.temporal.names import ActivityName
    from src.infra.temporal.policies import LIFECYCLE_RETRY_POLICY, PERSISTENCE_RETRY, SECURITY_RETRY, STORAGE_RETRY
    from src.infra.temporal.queues import CORE_QUEUE, PROCESSING_TASK_QUEUE, SECURITY_QUEUE, STORAGE_QUEUE


def extract_failure_code(error: BaseException, *, default: str) -> str:
    if isinstance(error, ActivityError):
        cause = error.cause
        if isinstance(cause, ApplicationError) and cause.type:
            return cause.type
        return "activity_failed"

    if isinstance(error, ApplicationError) and error.type:
        return error.type

    return default


async def _ensure_asset_ready(asset_id: UUID) -> None:
    target = await workflow.execute_activity(
        ActivityName.RESOLVE_SCAN_TARGET,
        asset_id,
        result_type=ScanTarget | None,  # type: ignore[arg-type]
        task_queue=CORE_QUEUE,
        start_to_close_timeout=timedelta(seconds=30),
        schedule_to_close_timeout=timedelta(minutes=5),
        retry_policy=PERSISTENCE_RETRY,
    )
    if target is None:
        return

    scanned = await workflow.execute_activity(
        ActivityName.SCAN_ASSET,
        target,
        result_type=ScanOutcome,
        task_queue=SECURITY_QUEUE,
        start_to_close_timeout=timedelta(minutes=10),
        schedule_to_close_timeout=timedelta(hours=1),
        heartbeat_timeout=timedelta(seconds=30),
        cancellation_type=workflow.ActivityCancellationType.WAIT_CANCELLATION_COMPLETED,
        retry_policy=SECURITY_RETRY,
    )
    if scanned.report is not None:
        await workflow.execute_activity(
            ActivityName.APPLY_SECURITY_REPORT,
            ApplySecurityReportInput(asset_id=asset_id, report=scanned.report),
            task_queue=CORE_QUEUE,
            start_to_close_timeout=timedelta(seconds=30),
            schedule_to_close_timeout=timedelta(minutes=5),
            retry_policy=PERSISTENCE_RETRY,
        )


async def start_processing(job_id: UUID) -> ProcessingStatus:
    return await workflow.execute_activity(
        ActivityName.START_PROCESSING,
        job_id,
        result_type=ProcessingStatus,
        task_queue=PROCESSING_TASK_QUEUE,
        start_to_close_timeout=timedelta(seconds=30),
        schedule_to_close_timeout=timedelta(minutes=3),
        retry_policy=LIFECYCLE_RETRY_POLICY,
    )


async def fail_processing(job_id: UUID, failure_code: str) -> ProcessingStatus:
    return await workflow.execute_activity(
        ActivityName.FAIL_PROCESSING,
        args=[job_id, failure_code],
        result_type=ProcessingStatus,
        task_queue=PROCESSING_TASK_QUEUE,
        start_to_close_timeout=timedelta(seconds=30),
        schedule_to_close_timeout=timedelta(minutes=5),
        retry_policy=LIFECYCLE_RETRY_POLICY,
    )


async def request_processing_cancellation(job_id: UUID) -> ProcessingStatus:
    return await workflow.execute_activity(
        ActivityName.REQUEST_PROCESSING_CANCELLATION,
        job_id,
        result_type=ProcessingStatus,
        task_queue=PROCESSING_TASK_QUEUE,
        start_to_close_timeout=timedelta(seconds=30),
        schedule_to_close_timeout=timedelta(minutes=5),
        retry_policy=LIFECYCLE_RETRY_POLICY,
    )


async def confirm_processing_cancellation(job_id: UUID) -> ProcessingStatus:
    return await workflow.execute_activity(
        ActivityName.CONFIRM_PROCESSING_CANCELLATION,
        job_id,
        result_type=ProcessingStatus,
        task_queue=PROCESSING_TASK_QUEUE,
        start_to_close_timeout=timedelta(seconds=30),
        schedule_to_close_timeout=timedelta(minutes=5),
        retry_policy=LIFECYCLE_RETRY_POLICY,
    )


async def cancel_processing(job_id: UUID) -> ProcessingStatus:
    status = await request_processing_cancellation(job_id)

    if status == ProcessingStatus.CANCELLING:
        return await confirm_processing_cancellation(job_id)

    return status


async def stage_and_publish(job_id: UUID, *, result: JsonObject, artifacts: Sequence[ArtifactStageSpec]) -> None:
    """Параллельно стейджит и сканирует все артефакты (1 .. N), затем атомарно завершает ``ProcessingJob``."""

    async def _prepare_one(spec: ArtifactStageSpec) -> StagedArtifact:
        asset_id = await workflow.execute_activity(
            ActivityName.STAGE_ARTIFACT,
            StageArtifactInput(job_id=job_id, spec=spec),
            result_type=UUID,
            task_queue=PROCESSING_TASK_QUEUE,
            start_to_close_timeout=timedelta(minutes=3),
            schedule_to_close_timeout=timedelta(minutes=10),
            cancellation_type=workflow.ActivityCancellationType.WAIT_CANCELLATION_COMPLETED,
            retry_policy=STORAGE_RETRY,
        )
        await _ensure_asset_ready(asset_id)
        return StagedArtifact(artifact_type=spec.artifact_type, asset_id=asset_id)

    staged = tuple(await asyncio.gather(*(_prepare_one(spec) for spec in artifacts)))

    await workflow.execute_activity(
        ActivityName.COMPLETE_PROCESSING,
        CompleteProcessingInput(job_id=job_id, result=result, artifacts=staged),
        task_queue=PROCESSING_TASK_QUEUE,
        start_to_close_timeout=timedelta(seconds=30),
        schedule_to_close_timeout=timedelta(minutes=5),
        cancellation_type=workflow.ActivityCancellationType.WAIT_CANCELLATION_COMPLETED,
        retry_policy=LIFECYCLE_RETRY_POLICY,
    )


async def purge_workspace_best_effort(job_id: UUID) -> None:
    try:
        await workflow.execute_activity(
            ActivityName.PURGE_PROCESSING_WORKSPACE,
            job_id,
            task_queue=STORAGE_QUEUE,
            start_to_close_timeout=timedelta(minutes=5),
            schedule_to_close_timeout=timedelta(minutes=15),
            heartbeat_timeout=timedelta(seconds=30),
            retry_policy=STORAGE_RETRY,
        )
    except ActivityError:
        workflow.logger.warning("Workspace purge failed for job %s", job_id)


async def run_processing_lifecycle(
    job_id: UUID,
    execute_body: Callable[[], Awaitable[None]],
    *,
    default_error_code: str,
) -> None:
    """Общий runner любого ProcessingWorkflow с единой семантикой отмены, ошибок и очистки."""

    try:
        status = await start_processing(job_id)
        if status == ProcessingStatus.CANCELLING:
            await confirm_processing_cancellation(job_id)
            await purge_workspace_best_effort(job_id)
            return

        if status != ProcessingStatus.RUNNING:
            return

        await execute_body()
        await purge_workspace_best_effort(job_id)

    except (asyncio.CancelledError, ActivityError, ApplicationError) as error:
        if is_cancelled_exception(error):
            status = await cancel_processing(job_id)
            await purge_workspace_best_effort(job_id)
            if status == ProcessingStatus.SUCCEEDED:
                return
            raise

        status = await fail_processing(job_id, extract_failure_code(error, default=default_error_code))
        if status == ProcessingStatus.CANCELLING:
            status = await confirm_processing_cancellation(job_id)

        await purge_workspace_best_effort(job_id)
        if status in {ProcessingStatus.CANCELLED, ProcessingStatus.SUCCEEDED}:
            return
        raise


__all__ = [
    "cancel_processing",
    "confirm_processing_cancellation",
    "extract_failure_code",
    "fail_processing",
    "purge_workspace_best_effort",
    "request_processing_cancellation",
    "run_processing_lifecycle",
    "stage_and_publish",
    "start_processing",
]
