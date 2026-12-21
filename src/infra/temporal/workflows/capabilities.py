"""Общий диспетчер capabilities операций (микро-батчинг, rate-limit ретраи и аудио-ветка)."""

from typing import Protocol

import asyncio
from collections.abc import Sequence
from dataclasses import replace
from datetime import timedelta
from itertools import batched
from uuid import UUID

from temporalio import workflow
from temporalio.common import RetryPolicy
from temporalio.exceptions import ActivityError, ApplicationError, is_cancelled_exception

with workflow.unsafe.imports_passed_through():
    from src.application.inference import InferenceTarget
    from src.application.transcription.dtos import (
        PreparedRecognition,
        RecognitionResultRef,
        RecognitionTarget,
        RecognitionTask,
        build_recognition_task,
    )
    from src.application.transcription.types import RecognitionMode
    from src.infra.temporal.contracts import (
        AssembleTranscriptInput,
        CollectSpeechTaskInput,
        PrepareAudioChunksInput,
        TaskOutcome,
        TranscriptionPlan,
        VideoAudioOutcome,
    )
    from src.infra.temporal.names import ActivityName
    from src.infra.temporal.policies import DEFAULT_RETRY_POLICY, STORAGE_RETRY
    from src.infra.temporal.queues import TRANSCRIPTION_TASK_QUEUE

WAIT_CANCELLATION = workflow.ActivityCancellationType.WAIT_CANCELLATION_COMPLETED
ASYNC_POLL_INTERVAL = timedelta(seconds=5)
ASYNC_RECOGNITION_TIMEOUT = timedelta(minutes=30)


class HasInferenceTarget(Protocol):
    @property
    def target(self) -> InferenceTarget: ...


def _next_attempt[T: HasInferenceTarget](task: T) -> T:
    return replace(task, target=replace(task.target, attempt=task.target.attempt + 1))  # type: ignore[type-var]


async def execute_batched_capability[T: HasInferenceTarget](
    tasks: Sequence[T],
    *,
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
    3. В режиме ``STRICT`` падает при исчерпании попыток, в ``BEST_EFFORT`` возвращает частичные результаты.
    """

    if not tasks:
        return {}

    semaphore = asyncio.Semaphore(max_concurrent_batches)
    results: dict[str, TaskOutcome] = {}

    async def _run_chunk(chunk: tuple[T, ...]) -> None:
        pending: dict[str, T] = {task.target.step: task for task in chunk}

        for attempt_round in range(1, max_attempts + 1):
            async with semaphore:
                outcomes = await workflow.execute_activity(
                    activity_name,
                    tuple(pending.values()),
                    result_type=tuple[TaskOutcome, ...],
                    task_queue=task_queue,
                    start_to_close_timeout=start_to_close_timeout,
                    schedule_to_close_timeout=start_to_close_timeout * 3,
                    heartbeat_timeout=timedelta(seconds=30),
                    cancellation_type=WAIT_CANCELLATION,
                    retry_policy=retry_policy,
                )

            to_retry: dict[str, T] = {}
            max_retry_after = 0.0

            for outcome in outcomes:
                if outcome.succeeded:
                    results[outcome.step] = outcome

                elif outcome.error_kind == "retryable" and attempt_round < max_attempts:
                    to_retry[outcome.step] = _next_attempt(pending[outcome.step])
                    max_retry_after = max(max_retry_after, outcome.retry_after_seconds or float(2**attempt_round))

                elif best_effort:
                    results[outcome.step] = outcome

                else:
                    code = outcome.error_code or "capability_failed"
                    raise ApplicationError(
                        f"Capability failed on {outcome.step}: {code}",
                        type=code,
                        non_retryable=True,
                    )

            if not to_retry:
                return

            await workflow.sleep(min(max_retry_after, 60.0))
            pending = to_retry

    chunks = [tuple(batch) for batch in batched(tasks, batch_size, strict=False)]
    await asyncio.gather(*(_run_chunk(chunk) for chunk in chunks))
    return results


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

    running = [asyncio.create_task(_one(task)) for task in tasks]
    group = asyncio.gather(*running)
    try:
        return list(await asyncio.shield(group))
    except BaseException:
        for handle in running:
            if not handle.done():
                handle.cancel()
        await asyncio.gather(*running, return_exceptions=True)
        await asyncio.gather(group, return_exceptions=True)
        raise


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
                activity_name=ActivityName.EXECUTE_SPEECH_BATCH,
                task_queue=TRANSCRIPTION_TASK_QUEUE,
                batch_size=4,
                max_concurrent_batches=max(1, plan.recognition_concurrency // 2),
                retry_policy=DEFAULT_RETRY_POLICY,
            )
            results = tuple(
                RecognitionResultRef(
                    chunk_index=by_step[step],
                    call_id=outcome.ref.call_id,
                    object_key=outcome.ref.object_key,
                )
                for step, outcome in outcomes.items()
                if outcome.ref is not None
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


__all__ = ["HasInferenceTarget", "execute_batched_capability", "execute_transcription_branch"]
