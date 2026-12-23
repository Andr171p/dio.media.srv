"""Общий диспетчер capabilities операций (микро-батчинг, rate-limit ретраи и аудио-ветка)."""

import asyncio
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass, replace
from datetime import timedelta
from itertools import batched
from uuid import UUID

from temporalio import workflow
from temporalio.common import RetryPolicy
from temporalio.exceptions import ActivityError, ApplicationError, is_cancelled_exception

with workflow.unsafe.imports_passed_through():
    from src.application.transcription.dtos import (
        PreparedRecognition,
        RecognitionResultRef,
        RecognitionTarget,
        RecognitionTask,
    )
    from src.application.transcription.routing import build_recognition_task
    from src.application.transcription.types import RecognitionMode
    from src.infra.temporal.contracts import (
        AssembleTranscriptInput,
        BatchImageItem,
        CollectSpeechTaskInput,
        OcrBatch,
        PrepareAudioChunksInput,
        TaskOutcome,
        TranscriptionPlan,
        VideoAudioOutcome,
        VisionBatch,
    )
    from src.infra.temporal.names import ActivityName
    from src.infra.temporal.policies import DEFAULT_RETRY_POLICY, STORAGE_RETRY
    from src.infra.temporal.queues import TRANSCRIPTION_TASK_QUEUE

    from .processing import extract_failure_code

WAIT_CANCELLATION = workflow.ActivityCancellationType.WAIT_CANCELLATION_COMPLETED
ASYNC_POLL_INTERVAL = timedelta(seconds=5)
ASYNC_RECOGNITION_TIMEOUT = timedelta(minutes=30)


async def gather_or_cancel[T](*aws: Awaitable[T]) -> list[T]:
    """``asyncio.gather`` завершается на первой ошибке или отмене, не дожидаясь остальных задач.

    Здесь остальные задачи отменяются и дожидаются: activities с ``WAIT_CANCELLATION_COMPLETED`` должны
    подтвердить остановку до перехода задачи в FAILED/CANCELLED и очистки workspace.
    """

    tasks = [asyncio.ensure_future(aw) for aw in aws]
    try:
        return list(await asyncio.gather(*tasks))
    except BaseException:
        for task in tasks:
            if not task.done():
                task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        raise


@dataclass(frozen=True, slots=True)
class BatchAdapter[I]:
    """Как из элементов собрать вход activity и как повторить элемент с ``attempt + 1``."""

    build_input: Callable[[tuple[I, ...]], object]
    step_of: Callable[[I], str]
    next_attempt: Callable[[I], I]


def image_batches(template: OcrBatch | VisionBatch) -> BatchAdapter[BatchImageItem]:
    return BatchAdapter(
        build_input=lambda items: replace(template, items=items),
        step_of=lambda item: item.step,
        next_attempt=lambda item: replace(item, attempt=item.attempt + 1),
    )


SPEECH_BATCHES = BatchAdapter[RecognitionTask](
    build_input=lambda tasks: tasks,
    step_of=lambda task: task.target.step,
    next_attempt=lambda task: replace(task, target=replace(task.target, attempt=task.target.attempt + 1)),
)


async def execute_batched_capability[I](
    items: Sequence[I],
    *,
    adapter: BatchAdapter[I],
    activity_name: str,
    task_queue: str,
    batch_size: int = 16,
    max_concurrent_batches: int = 4,
    max_attempts: int = 3,
    best_effort: bool = False,
    start_to_close_timeout: timedelta = timedelta(minutes=15),
    retry_policy: RetryPolicy,
) -> dict[str, TaskOutcome]:
    """
    1. Режет N задач на микро-батчи (защита Temporal History от 50K лимита).
    2. При 429/unavailable спит в Temporal (workflow.sleep) и ретраит ТОЛЬКО упавшие задачи с attempt + 1.
    3. В режиме ``STRICT`` падает при исчерпании попыток, в ``BEST_EFFORT`` возвращает частичные результаты,
       в том числе когда activity батча упала целиком (все его элементы считаются permanent-ошибками).
    """

    if not items:
        return {}

    semaphore = asyncio.Semaphore(max_concurrent_batches)
    results: dict[str, TaskOutcome] = {}

    async def _run_chunk(chunk: tuple[I, ...]) -> None:
        pending: dict[str, I] = {adapter.step_of(item): item for item in chunk}

        for attempt_round in range(1, max_attempts + 1):
            try:
                async with semaphore:
                    outcomes = await workflow.execute_activity(
                        activity_name,
                        adapter.build_input(tuple(pending.values())),
                        result_type=tuple[TaskOutcome, ...],
                        task_queue=task_queue,
                        start_to_close_timeout=start_to_close_timeout,
                        schedule_to_close_timeout=start_to_close_timeout * 3,
                        heartbeat_timeout=timedelta(seconds=30),
                        cancellation_type=WAIT_CANCELLATION,
                        retry_policy=retry_policy,
                    )
            except ActivityError as error:
                if is_cancelled_exception(error) or not best_effort:
                    raise

                code = extract_failure_code(error, default="capability_failed")
                workflow.logger.warning("Best-effort batch %s failed with %s", activity_name, code)
                results.update(
                    {step: TaskOutcome(step=step, error_kind="permanent", error_code=code) for step in pending}
                )
                return

            to_retry, retry_after = _collect_outcomes(
                outcomes,
                pending,
                results,
                adapter=adapter,
                attempt_round=attempt_round,
                can_retry=attempt_round < max_attempts,
                best_effort=best_effort,
            )
            if not to_retry:
                return

            await workflow.sleep(min(retry_after, 60.0))
            pending = to_retry

    chunks = [tuple(batch) for batch in batched(items, batch_size, strict=False)]
    await gather_or_cancel(*(_run_chunk(chunk) for chunk in chunks))
    return results


def _collect_outcomes[I](
    outcomes: Sequence[TaskOutcome],
    pending: dict[str, I],
    results: dict[str, TaskOutcome],
    *,
    adapter: BatchAdapter[I],
    attempt_round: int,
    can_retry: bool,
    best_effort: bool,
) -> tuple[dict[str, I], float]:
    """Раскладывает outcomes раунда: успехи и финальные ошибки в ``results``, retryable - в следующий раунд."""

    to_retry: dict[str, I] = {}
    retry_after = 0.0

    for outcome in outcomes:
        if outcome.succeeded:
            results[outcome.step] = outcome

        elif outcome.error_kind == "retryable" and can_retry:
            to_retry[outcome.step] = adapter.next_attempt(pending[outcome.step])
            retry_after = max(retry_after, outcome.retry_after_seconds or float(2**attempt_round))

        elif best_effort:
            results[outcome.step] = outcome

        else:
            code = outcome.error_code or "capability_failed"
            raise ApplicationError(f"Capability failed on {outcome.step}: {code}", type=code, non_retryable=True)

    return to_retry, retry_after


async def _wait_for_async_speech(call_id: UUID) -> None:
    deadline = workflow.now() + ASYNC_RECOGNITION_TIMEOUT

    while True:
        remaining = deadline - workflow.now()
        if remaining <= timedelta():
            raise ApplicationError("Recognition deadline exceeded", type="RecognitionTimeout", non_retryable=True)

        ready = await workflow.execute_activity(
            ActivityName.CHECK_SPEECH_TASK,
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
            await workflow.sleep(min(ASYNC_POLL_INTERVAL, remaining))


async def _run_async_speech_tasks(
    tasks: Sequence[RecognitionTask],
    *,
    concurrency: int,
) -> list[RecognitionResultRef]:
    semaphore = asyncio.Semaphore(max(1, concurrency))

    async def _one(task: RecognitionTask) -> RecognitionResultRef:
        async with semaphore:
            call_id = await workflow.execute_activity(
                ActivityName.SUBMIT_SPEECH_TASK,
                task,
                result_type=UUID,
                task_queue=TRANSCRIPTION_TASK_QUEUE,
                start_to_close_timeout=timedelta(minutes=3),
                schedule_to_close_timeout=timedelta(minutes=10),
                heartbeat_timeout=timedelta(seconds=30),
                cancellation_type=WAIT_CANCELLATION,
                retry_policy=DEFAULT_RETRY_POLICY,
            )
            await _wait_for_async_speech(call_id)
            return await workflow.execute_activity(
                ActivityName.COLLECT_SPEECH_TASK,
                CollectSpeechTaskInput(call_id=call_id, task=task),
                result_type=RecognitionResultRef,
                task_queue=TRANSCRIPTION_TASK_QUEUE,
                start_to_close_timeout=timedelta(minutes=3),
                schedule_to_close_timeout=timedelta(minutes=10),
                heartbeat_timeout=timedelta(seconds=30),
                cancellation_type=WAIT_CANCELLATION,
                retry_policy=DEFAULT_RETRY_POLICY,
            )

    return await gather_or_cancel(*(_one(task) for task in tasks))


def _build_speech_tasks(plan: TranscriptionPlan, targets: Sequence[RecognitionTarget]) -> tuple[RecognitionTask, ...]:
    return tuple(
        build_recognition_task(
            job_id=plan.job_id,
            step=f"{plan.step_prefix}:{target.chunk.index:06d}",
            chunk_target=target,
            spec=plan.spec,
            route=plan.route,
        )
        for target in targets
    )


async def execute_transcription_branch(
    plan: TranscriptionPlan | None,
    *,
    best_effort: bool = False,
) -> VideoAudioOutcome:
    """Универсальная ветка транскрибации: нарезка VAD-чанков -> Direct/Async ASR -> сборка ``Transcript``."""

    if plan is None:
        return VideoAudioOutcome()

    try:
        prepared = await workflow.execute_activity(
            ActivityName.PREPARE_AUDIO_CHUNKS,
            PrepareAudioChunksInput(
                job_id=plan.job_id,
                source_key=plan.source_key,
                source_version_id=plan.source_version_id,
                route=plan.route,
                namespace=plan.namespace,
            ),
            result_type=PreparedRecognition,
            task_queue=TRANSCRIPTION_TASK_QUEUE,
            start_to_close_timeout=timedelta(minutes=20),
            schedule_to_close_timeout=timedelta(minutes=60),
            heartbeat_timeout=timedelta(seconds=30),
            cancellation_type=WAIT_CANCELLATION,
            retry_policy=STORAGE_RETRY,
        )

        tasks = _build_speech_tasks(plan, prepared.targets)
        by_step = {task.target.step: task.chunk_target.chunk.index for task in tasks}

        if prepared.mode == RecognitionMode.DIRECT:
            outcomes = await execute_batched_capability(
                tasks,
                adapter=SPEECH_BATCHES,
                activity_name=ActivityName.EXECUTE_SPEECH_BATCH,
                task_queue=TRANSCRIPTION_TASK_QUEUE,
                batch_size=4,
                max_concurrent_batches=max(1, plan.recognition_concurrency // 2),
                retry_policy=DEFAULT_RETRY_POLICY,
            )
            results = tuple(
                RecognitionResultRef(chunk_index=by_step[step], call_id=ref.call_id, object_key=ref.object_key)
                for step, outcome in outcomes.items()
                if (ref := outcome.result_ref(plan.job_id)) is not None
            )
        elif prepared.mode == RecognitionMode.ASYNC:
            results = tuple(await _run_async_speech_tasks(tasks, concurrency=plan.recognition_concurrency))
        else:
            raise ApplicationError(
                f"Unsupported recognition mode: {prepared.mode}",
                type="InvalidRecognitionMode",
                non_retryable=True,
            )

        await workflow.execute_activity(
            ActivityName.ASSEMBLE_TRANSCRIPT,
            AssembleTranscriptInput(
                job_id=plan.job_id,
                prepared=prepared,
                results=results,
                spec=plan.spec,
                output_key=plan.output_key,
                offset_ms=plan.offset_ms,
            ),
            result_type=str,
            task_queue=TRANSCRIPTION_TASK_QUEUE,
            start_to_close_timeout=timedelta(minutes=3),
            schedule_to_close_timeout=timedelta(minutes=10),
            heartbeat_timeout=timedelta(seconds=30),
            cancellation_type=WAIT_CANCELLATION,
            retry_policy=DEFAULT_RETRY_POLICY,
        )
        return VideoAudioOutcome(transcript_ready=True, failed_count=0)

    except (ActivityError, ApplicationError) as error:
        if is_cancelled_exception(error) or not best_effort:
            raise
        workflow.logger.warning("Best-effort transcription branch failed for job %s", plan.job_id)
        return VideoAudioOutcome(transcript_ready=False, failed_count=1)


__all__ = [
    "SPEECH_BATCHES",
    "BatchAdapter",
    "execute_batched_capability",
    "execute_transcription_branch",
    "gather_or_cancel",
    "image_batches",
]
