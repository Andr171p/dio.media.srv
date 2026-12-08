import asyncio
from datetime import timedelta
from uuid import UUID

from temporalio import workflow
from temporalio.common import RetryPolicy
from temporalio.exceptions import ApplicationError

from src.application.transcription import PreparedRecognition, RecognitionMode, RecognitionResultRef, RecognitionTarget


async def recognize_targets(
    job_id: UUID,
    prepared: PreparedRecognition,
    *,
    concurrency: int = 8,
) -> tuple[RecognitionResultRef, ...]:
    """Вспомогательный helper для ограничения конкурентности распознавания чанков.

    Этот helper:
     - ограничивает количество одновременно обрабатываемых чанков;
     - не ждёт завершения всей группы;
     - сохраняет исходный порядок результатов;
     - при ошибке инициирует отмену остальных задач.
    """

    if concurrency <= 0:
        raise ValueError("Concurrency must be positive")

    semaphore = asyncio.Semaphore(concurrency)

    async def recognize(target: RecognitionTarget) -> RecognitionResultRef:
        async with semaphore:
            return await recognize_target(job_id, target, prepared.mode)

    tasks = [asyncio.create_task(recognize(target)) for target in prepared.targets]

    try:
        return tuple(await asyncio.gather(*tasks))

    except BaseException:
        for task in tasks:
            task.cancel()

        await asyncio.gather(*tasks, return_exceptions=True)
        raise


async def recognize_target(job_id: UUID, target: RecognitionTarget, mode: RecognitionMode) -> RecognitionResultRef:
    call_id = await workflow.execute_activity(
        "submit_recognition",
        args=[job_id, target],
        result_type=UUID,
        task_queue="media-asr-submit",
        start_to_close_timeout=timedelta(minutes=3),
        retry_policy=RetryPolicy(maximum_attempts=1),
        cancellation_type=workflow.ActivityCancellationType.WAIT_CANCELLATION_COMPLETED,
    )

    deadline = workflow.now() + timedelta(minutes=30)  # стоит вынести в конфиг

    while workflow.now() < deadline:
        ready = await workflow.execute_activity(
            "check_recognition",
            call_id,
            result_type=bool,
            task_queue="media-asr-poll",
            start_to_close_timeout=timedelta(seconds=30),
            schedule_to_close_timeout=timedelta(minutes=2),
            retry_policy=RetryPolicy(maximum_attempts=3),
        )

        if ready:
            return await workflow.execute_activity(
                "collect_recognition",
                call_id,
                result_type=RecognitionResultRef,
                task_queue="media-asr",
                start_to_close_timeout=timedelta(minutes=3),
                retry_policy=RetryPolicy(maximum_attempts=3),
            )

    raise ApplicationError("Recognition deadline exceeded", type="RecognitionTimeout", non_retryable=True)
