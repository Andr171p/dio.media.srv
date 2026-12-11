"""Общие операции lifecycle ``ProcessingJob``."""

from uuid import UUID

from temporalio import activity

from src.application.processing import commands
from src.domain.processing import ProcessingStatus
from src.infra.temporal.dependencies.processing import get_processing_deps, session_factory
from src.infra.temporal.names import ActivityName


@activity.defn(name=ActivityName.START_PROCESSING)
async def start_processing(job_id: UUID) -> ProcessingStatus:
    deps = get_processing_deps()

    async with session_factory() as session:
        job = await commands.start_processing_job(
            job_id,
            asset_repository=deps.asset_repository(session),
            job_repository=deps.job_repository(session),
            outbox=deps.outbox(session),
            uow=session,
        )
        return job.status


@activity.defn(name=ActivityName.FAIL_PROCESSING)
async def fail_processing(job_id: UUID, failure_code: str) -> ProcessingStatus:
    deps = get_processing_deps()

    async with session_factory() as session:
        job = await commands.fail_processing_job(
            job_id,
            failure_code=failure_code,
            job_repository=deps.job_repository(session),
            outbox=deps.outbox(session),
            uow=session,
        )
        return job.status


@activity.defn(name=ActivityName.REQUEST_PROCESSING_CANCELLATION)
async def request_processing_cancellation(job_id: UUID) -> ProcessingStatus:
    deps = get_processing_deps()

    async with session_factory() as session:
        job = await commands.cancel_processing_job(
            job_id,
            job_repository=deps.job_repository(session),
            outbox=deps.outbox(session),
            uow=session,
        )
        return job.status


@activity.defn(name=ActivityName.CONFIRM_PROCESSING_CANCELLATION)
async def confirm_processing_cancellation(job_id: UUID) -> ProcessingStatus:
    deps = get_processing_deps()

    async with session_factory() as session:
        job = await commands.confirm_processing_cancellation(
            job_id,
            job_repository=deps.job_repository(session),
            outbox=deps.outbox(session),
            uow=session,
        )
        return job.status
