import asyncio
from datetime import timedelta
from uuid import UUID

from temporalio import workflow
from temporalio.exceptions import ActivityError, ApplicationError, is_cancelled_exception

with workflow.unsafe.imports_passed_through():
    from src.application.ingestion.dtos import ScanTarget
    from src.application.transcription.dtos import PreparedRecognition, RecognitionResultRef, RecognitionTarget
    from src.application.transcription.types import RecognitionMode
    from src.domain.processing import ProcessingStatus
    from src.infra.temporal.config import TranscriptionWorkerConfig
    from src.infra.temporal.contracts import ApplySecurityReportInput, ScanOutcome
    from src.infra.temporal.names import ActivityName, WorkflowName
    from src.infra.temporal.policies import DEFAULT_RETRY_POLICY, PERSISTENCE_RETRY, SECURITY_RETRY, STORAGE_RETRY
    from src.infra.temporal.queues import CORE_QUEUE, SECURITY_QUEUE, TRANSCRIPTION_TASK_QUEUE

    from .processing import cancel_processing, confirm_processing_cancellation, fail_processing, start_processing

transcription_worker_config = TranscriptionWorkerConfig()

WAIT_CANCELLATION = workflow.ActivityCancellationType.WAIT_CANCELLATION_COMPLETED

POLL_INTERVAL = timedelta(seconds=5)
RECOGNITION_TIMEOUT = timedelta(minutes=30)


async def _recognize_direct(job_id: UUID, target: RecognitionTarget) -> RecognitionResultRef:
    return await workflow.execute_activity(
        ActivityName.RECOGNIZE_AUDIO,
        args=[job_id, target],
        result_type=RecognitionResultRef,
        task_queue=TRANSCRIPTION_TASK_QUEUE,
        start_to_close_timeout=timedelta(minutes=5),
        schedule_to_close_timeout=timedelta(minutes=15),
        heartbeat_timeout=timedelta(seconds=30),
        cancellation_type=WAIT_CANCELLATION,
        retry_policy=DEFAULT_RETRY_POLICY,
    )


async def _recognize_async(job_id: UUID, target: RecognitionTarget) -> RecognitionResultRef:
    call_id = await workflow.execute_activity(
        ActivityName.SUBMIT_RECOGNITION,
        args=[job_id, target],
        result_type=UUID,
        task_queue=TRANSCRIPTION_TASK_QUEUE,
        start_to_close_timeout=timedelta(minutes=3),
        schedule_to_close_timeout=timedelta(minutes=10),
        heartbeat_timeout=timedelta(seconds=30),
        cancellation_type=WAIT_CANCELLATION,
        retry_policy=DEFAULT_RETRY_POLICY,
    )

    await _wait_for_recognition(call_id)

    return await workflow.execute_activity(
        ActivityName.COLLECT_RECOGNITION,
        args=[job_id, call_id, target],
        result_type=RecognitionResultRef,
        task_queue=TRANSCRIPTION_TASK_QUEUE,
        start_to_close_timeout=timedelta(minutes=3),
        schedule_to_close_timeout=timedelta(minutes=10),
        heartbeat_timeout=timedelta(seconds=30),
        cancellation_type=WAIT_CANCELLATION,
        retry_policy=DEFAULT_RETRY_POLICY,
    )


async def _wait_for_recognition(call_id: UUID) -> None:
    deadline = workflow.now() + RECOGNITION_TIMEOUT

    while True:
        remaining = deadline - workflow.now()

        if remaining <= timedelta():
            raise ApplicationError("Recognition deadline exceeded", type="RecognitionTimeout", non_retryable=True)

        ready = await workflow.execute_activity(
            ActivityName.CHECK_RECOGNITION,
            call_id,
            result_type=bool,
            task_queue=TRANSCRIPTION_TASK_QUEUE,
            start_to_close_timeout=min(timedelta(seconds=30), remaining),
            schedule_to_close_timeout=min(timedelta(minutes=2), remaining),
            cancellation_type=WAIT_CANCELLATION,
            retry_policy=DEFAULT_RETRY_POLICY,
        )

        if ready:
            return

        remaining = deadline - workflow.now()

        if remaining > timedelta():
            await workflow.sleep(min(POLL_INTERVAL, remaining))


async def _recognize_target(job_id: UUID, target: RecognitionTarget, mode: RecognitionMode) -> RecognitionResultRef:
    match mode:
        case RecognitionMode.DIRECT:
            return await _recognize_direct(job_id, target)

        case RecognitionMode.ASYNC:
            return await _recognize_async(job_id, target)

    raise ApplicationError(f"Unsupported recognition mode: {mode}", type="InvalidRecognitionMode", non_retryable=True)


async def _recognize_targets(
    job_id: UUID,
    prepared: PreparedRecognition,
    *,
    concurrency: int = 8,
) -> list[RecognitionResultRef]:
    """Реализует конкурентную трансрибацию чанков используя sliding concurrency window."""

    if concurrency <= 0:
        raise ApplicationError("Recognition concurrency must be positive", non_retryable=True)

    semaphore = asyncio.Semaphore(concurrency)

    async def recognize(target: RecognitionTarget) -> RecognitionResultRef:
        async with semaphore:
            return await _recognize_target(job_id, target, prepared.mode)

    tasks = [asyncio.create_task(recognize(target)) for target in prepared.targets]
    group = asyncio.gather(*tasks)

    try:
        return list(await asyncio.shield(group))

    except BaseException:
        for task in tasks:
            if not task.done():
                task.cancel()

        # Дожидаемся прекращения всех дочерних операций.
        await asyncio.gather(*tasks, return_exceptions=True)

        # Получаем исключение исходного gather, в том числе при отмене родительского workflow.
        await asyncio.gather(group, return_exceptions=True)

        raise


async def _prepare(job_id: UUID) -> PreparedRecognition:
    return await workflow.execute_activity(
        ActivityName.PREPARE_RECOGNITION_TARGETS,
        job_id,
        result_type=PreparedRecognition,
        task_queue=TRANSCRIPTION_TASK_QUEUE,
        start_to_close_timeout=timedelta(minutes=20),
        schedule_to_close_timeout=timedelta(minutes=60),
        heartbeat_timeout=timedelta(seconds=30),
        cancellation_type=WAIT_CANCELLATION,
        retry_policy=STORAGE_RETRY,
    )


async def _purge_workspace(job_id: UUID) -> None:
    """Best-effort: scratch cleanup must not fail an already-terminal job."""

    try:
        await workflow.execute_activity(
            ActivityName.PURGE_PROCESSING_WORKSPACE,
            job_id,
            task_queue=TRANSCRIPTION_TASK_QUEUE,
            start_to_close_timeout=timedelta(minutes=5),
            schedule_to_close_timeout=timedelta(minutes=15),
            heartbeat_timeout=timedelta(seconds=30),
            retry_policy=STORAGE_RETRY,
        )
    except ActivityError:
        workflow.logger.warning("Processing workspace purge failed for job %s", job_id)


async def _merge(job_id: UUID, prepared: PreparedRecognition, results: list[RecognitionResultRef]) -> str:
    return await workflow.execute_activity(
        ActivityName.MERGE_TRANSCRIPTS,
        args=[job_id, prepared, results],
        result_type=str,
        task_queue=TRANSCRIPTION_TASK_QUEUE,
        start_to_close_timeout=timedelta(minutes=3),
        schedule_to_close_timeout=timedelta(minutes=10),
        heartbeat_timeout=timedelta(seconds=30),
        cancellation_type=WAIT_CANCELLATION,
        retry_policy=DEFAULT_RETRY_POLICY,
    )


async def _stage(job_id: UUID) -> UUID:
    return await workflow.execute_activity(
        ActivityName.STAGE_TRANSCRIPT,
        job_id,
        result_type=UUID,
        task_queue=TRANSCRIPTION_TASK_QUEUE,
        start_to_close_timeout=timedelta(minutes=3),
        schedule_to_close_timeout=timedelta(minutes=10),
        heartbeat_timeout=timedelta(seconds=30),
        cancellation_type=WAIT_CANCELLATION,
        retry_policy=DEFAULT_RETRY_POLICY,
    )


async def _publish(job_id: UUID, asset_id: UUID) -> None:
    await workflow.execute_activity(
        ActivityName.PUBLISH_TRANSCRIPT,
        args=[job_id, asset_id],
        task_queue=TRANSCRIPTION_TASK_QUEUE,
        start_to_close_timeout=timedelta(minutes=3),
        schedule_to_close_timeout=timedelta(minutes=10),
        heartbeat_timeout=timedelta(seconds=30),
        cancellation_type=WAIT_CANCELLATION,
        retry_policy=DEFAULT_RETRY_POLICY,
    )


async def _ensure_asset_ready(asset_id: UUID) -> None:
    """Сканирует generated ``Asset`` и переводит его в ``READY`` перед публикацией ``ProcessingJob``."""

    target = await workflow.execute_activity(
        ActivityName.RESOLVE_SCAN_TARGET,
        asset_id,
        # Temporal SDK stubs reject ``ScanTarget | None`` (UnionType) for result_type.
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
        return error.type or "transcription_failed"

    return "transcription_failed"


@workflow.defn(name=WorkflowName.TRANSCRIPTION)
class TranscriptionWorkflow:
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

            prepared = await _prepare(job_id)

            results = await _recognize_targets(
                job_id,
                prepared,
                concurrency=transcription_worker_config.recognition_concurrency,
            )

            await _merge(job_id, prepared, results)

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
