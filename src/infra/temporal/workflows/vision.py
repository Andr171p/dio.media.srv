"""Vision workflow: analyze -> finalize -> stage -> scan -> publish -> purge."""

import asyncio
from datetime import timedelta
from functools import partial
from uuid import UUID

from temporalio import workflow
from temporalio.exceptions import ActivityError, ApplicationError, is_cancelled_exception

with workflow.unsafe.imports_passed_through():
    from src.application.ingestion.dtos import ScanTarget
    from src.domain.processing import ProcessingStatus
    from src.infra.temporal.contracts import ApplySecurityReportInput, ScanOutcome
    from src.infra.temporal.names import ActivityName, WorkflowName
    from src.infra.temporal.policies import (
        DEFAULT_RETRY_POLICY,
        PERSISTENCE_RETRY,
        SECURITY_RETRY,
        STORAGE_RETRY,
        VISION_RETRY_POLICY,
    )
    from src.infra.temporal.queues import CORE_QUEUE, SECURITY_QUEUE, VISION_TASK_QUEUE

    from .processing import cancel_processing, confirm_processing_cancellation, fail_processing, start_processing

WAIT_CANCELLATION = workflow.ActivityCancellationType.WAIT_CANCELLATION_COMPLETED

_execute_vision_step = partial(
    workflow.execute_activity,
    task_queue=VISION_TASK_QUEUE,
    start_to_close_timeout=timedelta(minutes=3),
    schedule_to_close_timeout=timedelta(minutes=10),
    heartbeat_timeout=timedelta(seconds=30),
    cancellation_type=WAIT_CANCELLATION,
    retry_policy=DEFAULT_RETRY_POLICY,
)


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
        cancellation_type=WAIT_CANCELLATION,
        retry_policy=SECURITY_RETRY,
    )
    if scanned.report is None:
        return

    await workflow.execute_activity(
        ActivityName.APPLY_SECURITY_REPORT,
        ApplySecurityReportInput(asset_id=asset_id, report=scanned.report),
        task_queue=CORE_QUEUE,
        start_to_close_timeout=timedelta(seconds=30),
        schedule_to_close_timeout=timedelta(minutes=5),
        retry_policy=PERSISTENCE_RETRY,
    )


async def _purge_workspace(job_id: UUID) -> None:
    try:
        await _execute_vision_step(
            ActivityName.PURGE_PROCESSING_WORKSPACE,
            job_id,
            start_to_close_timeout=timedelta(minutes=5),
            schedule_to_close_timeout=timedelta(minutes=15),
            retry_policy=STORAGE_RETRY,
        )
    except ActivityError:
        workflow.logger.warning("Processing workspace purge failed for job %s", job_id)


def _failure_code(error: BaseException) -> str:
    if isinstance(error, ActivityError):
        cause = error.cause
        if isinstance(cause, ApplicationError) and cause.type:
            return cause.type

        return "activity_failed"

    if isinstance(error, ApplicationError) and error.type:
        return error.type

    return "vision_failed"


@workflow.defn(name=WorkflowName.VISION)
class VisionWorkflow:
    @workflow.run
    async def run(self, job_id: UUID) -> None:
        try:
            status = await start_processing(job_id)
            if status == ProcessingStatus.CANCELLING:
                await confirm_processing_cancellation(job_id)
                await _purge_workspace(job_id)
                return

            if status != ProcessingStatus.RUNNING:
                return

            call_id = await _execute_vision_step(
                ActivityName.ANALYZE_IMAGE,
                job_id,
                result_type=UUID,
                start_to_close_timeout=timedelta(minutes=20),
                schedule_to_close_timeout=timedelta(minutes=45),
                retry_policy=VISION_RETRY_POLICY,
            )
            await _execute_vision_step(ActivityName.FINALIZE_VISION, args=[job_id, call_id])
            asset_id = await _execute_vision_step(ActivityName.STAGE_VISION, job_id, result_type=UUID)
            await _ensure_asset_ready(asset_id)
            await _execute_vision_step(ActivityName.PUBLISH_VISION, args=[job_id, asset_id])
            await _purge_workspace(job_id)

        except (asyncio.CancelledError, ActivityError, ApplicationError) as error:
            if is_cancelled_exception(error):
                status = await cancel_processing(job_id)
                await _purge_workspace(job_id)

                if status == ProcessingStatus.SUCCEEDED:
                    return

                raise

            status = await fail_processing(job_id, _failure_code(error))
            if status == ProcessingStatus.CANCELLING:
                status = await confirm_processing_cancellation(job_id)

            await _purge_workspace(job_id)

            if status in {ProcessingStatus.CANCELLED, ProcessingStatus.SUCCEEDED}:
                return

            raise
