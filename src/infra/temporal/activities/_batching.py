"""Общий runner элементов батча для всех capabilities (OCR, Vision, Transcription, ...)."""

from collections.abc import Awaitable, Callable, Sequence

from temporalio import activity

from src.application.inference import InferenceResultRef
from src.application.inference.provider_errors import ProviderError, ProviderErrorType
from src.infra.observability import media_metrics
from src.infra.temporal.activities.utils import heartbeat_every
from src.infra.temporal.contracts import TaskOutcome


async def run_capability_batch[T](
    tasks: Sequence[T],
    *,
    get_step: Callable[[T], str],
    execute_one: Callable[[T], Awaitable[InferenceResultRef]],
    on_progress: Callable[[int, int], Awaitable[None]] | None = None,
) -> tuple[TaskOutcome, ...]:
    """Исполняет микро-батч задач с heartbeat и классификацией ``ProviderError``."""

    outcomes: list[TaskOutcome] = []
    total = len(tasks)

    async with heartbeat_every():
        for index, task in enumerate(tasks):
            step = get_step(task)
            activity.heartbeat({"index": index, "step": step})

            try:
                ref = await execute_one(task)
                outcomes.append(TaskOutcome(step=step, call_id=ref.call_id))
            except ProviderError as err:
                media_metrics.provider_error(provider=err.provider, error_type=err.error_type.value)
                is_retryable = err.error_type == ProviderErrorType.UNAVAILABLE
                outcomes.append(
                    TaskOutcome(
                        step=step,
                        error_kind="retryable" if is_retryable else "permanent",
                        error_code=err.code or err.error_type.value,
                        retry_after_seconds=err.retry_after,
                    )
                )

            if on_progress is not None:
                await on_progress(index + 1, total)

    return tuple(outcomes)


__all__ = ["run_capability_batch"]
