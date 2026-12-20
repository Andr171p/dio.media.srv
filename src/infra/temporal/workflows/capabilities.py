"""Общий диспетчер capabilities операций."""

from typing import Protocol

import asyncio
from collections.abc import Sequence
from dataclasses import replace
from datetime import timedelta
from itertools import batched

from temporalio import workflow
from temporalio.common import RetryPolicy
from temporalio.exceptions import ApplicationError

with workflow.unsafe.imports_passed_through():
    from src.application.inference import InferenceTarget
    from src.infra.temporal.contracts import TaskOutcome


class HasInferenceTarget(Protocol):
    @property
    def target(self) -> InferenceTarget: ...


def _next_attempt[T: HasInferenceTarget](task: T) -> T:
    return replace(task, target=replace(task.target, attempt=task.target.attempt + 1))  # type: ignore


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
                    heartbeat_timeout=timedelta(seconds=30),
                    cancellation_type=workflow.ActivityCancellationType.WAIT_CANCELLATION_COMPLETED,
                    retry_policy=retry_policy,
                )

            to_retry: dict[str, T] = {}
            max_retry_after = 0.0

            for outcome in outcomes:

                if outcome.succeeded:
                    results[outcome.step] = outcome

                elif outcome.error_kind == "retryable" and attempt_round < max_attempts:
                    to_retry[outcome.step] = _next_attempt(pending[outcome.step])
                    max_retry_after = max(max_retry_after, outcome.retry_after_seconds or (2.0**attempt_round))

                elif best_effort:
                    results[outcome.step] = outcome

                else:
                    raise ApplicationError(
                        f"Capability failed on {outcome.step}: {outcome.error_code}",
                        type=f"CapabilityError:{outcome.error_code}",
                        non_retryable=True,
                    )

            if not to_retry:
                return

            await workflow.sleep(min(max_retry_after, 60.0))
            pending = to_retry

    chunks = [tuple(batch) for batch in batched(tasks, batch_size, strict=False)]
    await asyncio.gather(*(_run_chunk(chunk) for chunk in chunks))
    return results
