"""OCR processing workflow: recognize -> finalize -> stage -> scan -> publish -> purge."""

import asyncio
from datetime import timedelta
from uuid import UUID

from temporalio import workflow
from temporalio.common import RetryPolicy
from temporalio.exceptions import ActivityError, ApplicationError, is_cancelled_exception

with workflow.unsafe.imports_passed_through():
    from src.application.ingestion.dtos import ScanTarget
    from src.domain.processing import ProcessingStatus
    from src.infra.temporal.contracts import ApplySecurityReportInput, ScanOutcome
    from src.infra.temporal.names import ActivityName, WorkflowName
    from src.infra.temporal.policies import (
        DEFAULT_RETRY_POLICY,
        OCR_CLOUD_RETRY_POLICY,
        OCR_LOCAL_RETRY_POLICY,
        PERSISTENCE_RETRY,
        SECURITY_RETRY,
        STORAGE_RETRY,
    )
    from src.infra.temporal.queues import CORE_QUEUE, OCR_CLOUD_TASK_QUEUE, OCR_LOCAL_TASK_QUEUE, SECURITY_QUEUE

    from .processing import cancel_processing, confirm_processing_cancellation, fail_processing, start_processing

WAIT_CANCELLATION = workflow.ActivityCancellationType.WAIT_CANCELLATION_COMPLETED

RAPIDOCR_PROVIDER = "rapidocr"


def _recognition_queue(provider: str) -> str:
    return OCR_LOCAL_TASK_QUEUE if provider == RAPIDOCR_PROVIDER else OCR_CLOUD_TASK_QUEUE


def _recognition_retry(provider: str) -> RetryPolicy:
    return OCR_LOCAL_RETRY_POLICY if provider == RAPIDOCR_PROVIDER else OCR_CLOUD_RETRY_POLICY


async def _resolve_provider(job_id: UUID) -> str:
    return await workflow.execute_activity(
        ActivityName.RESOLVE_OCR_PROVIDER,
        job_id,
        result_type=str,
        task_queue=OCR_LOCAL_TASK_QUEUE,
        start_to_close_timeout=timedelta(seconds=30),
        schedule_to_close_timeout=timedelta(minutes=5),
        retry_policy=PERSISTENCE_RETRY,
    )


async def _recognize(job_id: UUID, *, provider: str, attempt: int = 1) -> UUID:
    return await workflow.execute_activity(
        ActivityName.RECOGNIZE_IMAGE,
        args=[job_id, attempt],
        result_type=UUID,
        task_queue=_recognition_queue(provider),
        start_to_close_timeout=timedelta(minutes=10),
        schedule_to_close_timeout=timedelta(minutes=30),
        heartbeat_timeout=timedelta(seconds=30),
        cancellation_type=WAIT_CANCELLATION,
        retry_policy=_recognition_retry(provider),
    )


async def _finalize(job_id: UUID, call_id: UUID) -> str:
    return await workflow.execute_activity(
        ActivityName.FINALIZE_OCR,
        args=[job_id, call_id],
        result_type=str,
        task_queue=OCR_LOCAL_TASK_QUEUE,
        start_to_close_timeout=timedelta(minutes=3),
        schedule_to_close_timeout=timedelta(minutes=10),
        heartbeat_timeout=timedelta(seconds=30),
        cancellation_type=WAIT_CANCELLATION,
        retry_policy=DEFAULT_RETRY_POLICY,
    )


async def _stage(job_id: UUID) -> UUID:
    return await workflow.execute_activity(
        ActivityName.STAGE_OCR,
        job_id,
        result_type=UUID,
        task_queue=OCR_LOCAL_TASK_QUEUE,
        start_to_close_timeout=timedelta(minutes=3),
        schedule_to_close_timeout=timedelta(minutes=10),
        heartbeat_timeout=timedelta(seconds=30),
        cancellation_type=WAIT_CANCELLATION,
        retry_policy=DEFAULT_RETRY_POLICY,
    )


async def _publish(job_id: UUID, asset_id: UUID) -> None:
    await workflow.execute_activity(
        ActivityName.PUBLISH_OCR,
        args=[job_id, asset_id],
        task_queue=OCR_LOCAL_TASK_QUEUE,
        start_to_close_timeout=timedelta(minutes=3),
        schedule_to_close_timeout=timedelta(minutes=10),
        heartbeat_timeout=timedelta(seconds=30),
        cancellation_type=WAIT_CANCELLATION,
        retry_policy=DEFAULT_RETRY_POLICY,
    )


async def _purge_workspace(job_id: UUID) -> None:
    """Best-effort: ошибка cleanup не должна ломать уже терминальный ``ProcessingJob``."""

    try:
        await workflow.execute_activity(
            ActivityName.PURGE_PROCESSING_WORKSPACE,
            job_id,
            task_queue=OCR_LOCAL_TASK_QUEUE,
            start_to_close_timeout=timedelta(minutes=5),
            schedule_to_close_timeout=timedelta(minutes=15),
            heartbeat_timeout=timedelta(seconds=30),
            retry_policy=STORAGE_RETRY,
        )
    except ActivityError:
        workflow.logger.warning("Processing workspace purge failed for job %s", job_id)


async def _ensure_asset_ready(asset_id: UUID) -> None:
    """Сканирует generated ``Asset`` и переводит его в ``READY`` перед публикацией."""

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


def _failure_code(error: BaseException) -> str:
    if isinstance(error, ActivityError):
        cause = error.cause

        if isinstance(cause, ApplicationError):
            return cause.type or "activity_failed"

        return "activity_failed"

    if isinstance(error, ApplicationError):
        return error.type or "ocr_failed"

    return "ocr_failed"


@workflow.defn(name=WorkflowName.OCR)
class OcrWorkflow:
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

            provider = await _resolve_provider(job_id)
            call_id = await _recognize(job_id, provider=provider)
            await _finalize(job_id, call_id)

            asset_id = await _stage(job_id)
            await _ensure_asset_ready(asset_id)
            await _publish(job_id, asset_id)
            await _purge_workspace(job_id)

        except (asyncio.CancelledError, ActivityError, ApplicationError) as error:
            if is_cancelled_exception(error):
                status = await cancel_processing(job_id)
                await _purge_workspace(job_id)

                if status == ProcessingStatus.SUCCEEDED:
                    return

                raise

            status = await fail_processing(job_id, _failure_code(error))
            await _purge_workspace(job_id)

            if status == ProcessingStatus.CANCELLING:
                await confirm_processing_cancellation(job_id)
                return

            if status in {ProcessingStatus.CANCELLED, ProcessingStatus.SUCCEEDED}:
                return

            raise
