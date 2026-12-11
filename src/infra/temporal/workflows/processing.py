"""Вспомогательные activities для других processing specific workflows."""

from datetime import timedelta
from uuid import UUID

from temporalio import workflow

with workflow.unsafe.imports_passed_through():
    from src.domain.processing import ProcessingStatus
    from src.infra.temporal.names import ActivityName
    from src.infra.temporal.policies import LIFECYCLE_RETRY_POLICY
    from src.infra.temporal.queues import PROCESSING_TASK_QUEUE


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


__all__ = [
    "cancel_processing",
    "confirm_processing_cancellation",
    "fail_processing",
    "request_processing_cancellation",
    "start_processing",
]
