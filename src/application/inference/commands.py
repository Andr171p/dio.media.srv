"""Низкоуровневые application команды, отвечающие за конкретные транзакции."""

from collections.abc import Callable
from datetime import UTC, datetime
from uuid import UUID, uuid4

from ddf.application.exceptions import NotFoundError
from ddf.application.uow import UnitOfWork

from .calls import (
    InferenceCall,
    InferenceStatus,
    abandon_call,
    attach_provider_request,
    complete_call,
    fail_call,
    mark_call_unknown,
    record_usage,
)
from .dtos import ModelRef
from .events import build_inference_usage_updated_event_from_call
from .exceptions import InferenceCallConflictError, InferenceRevisionConflictError
from .repositories import InferenceCallRepository, InferenceReservation
from .scopes import UsagePublisher
from .usage import Usage

type InferenceTransition = Callable[[InferenceCall], InferenceCall]


async def reserve_inference_call(
    job_id: UUID,
    step: str,
    model: ModelRef,
    *,
    repository: InferenceCallRepository,
    publish_usage: UsagePublisher,
    uow: UnitOfWork,
    attempt: int = 1,
) -> InferenceReservation:
    if attempt < 1:
        raise ValueError("Attempt must be positive")

    if not step.strip():
        raise ValueError("Step must not be empty")

    now = datetime.now(UTC)

    candidate = InferenceCall(
        id=uuid4(),
        job_id=job_id,
        step=step,
        attempt=attempt,
        provider=model.provider,
        model=model.id,
        status=InferenceStatus.RUNNING,
        created_at=now,
        updated_at=now,
    )

    reservation = await repository.reserve(candidate)
    call = reservation.call

    if call.provider != model.provider or call.model != model.id:
        raise InferenceCallConflictError(call.id, "model")

    if reservation.acquired:
        await publish_usage(build_inference_usage_updated_event_from_call(call))

    await uow.commit()

    return reservation


async def _update_inference_call(
    call_id: UUID,
    transition: InferenceTransition,
    *,
    repository: InferenceCallRepository,
    publish_usage: UsagePublisher,
    uow: UnitOfWork,
) -> InferenceCall:
    """"""

    if (current := await repository.get(call_id)) is None:
        raise NotFoundError(f"Inference call with ID {call_id} not found.")

    updated = transition(current)

    if updated != current:
        applied = await repository.update_versioned(updated, expected_revision=current.revision)

        if not applied:
            raise InferenceRevisionConflictError(call_id, current.revision)

        await publish_usage(build_inference_usage_updated_event_from_call(updated))

    await uow.commit()

    return updated


async def register_provider_request(
    call_id: UUID,
    provider_request_id: str,
    *,
    repository: InferenceCallRepository,
    publish_usage: UsagePublisher,
    uow: UnitOfWork,
) -> InferenceCall:
    return await _update_inference_call(
        call_id,
        lambda call: attach_provider_request(call, provider_request_id, now=datetime.now(UTC)),
        repository=repository,
        publish_usage=publish_usage,
        uow=uow,
    )


async def record_inference_usage(
    call_id: UUID,
    usage: Usage,
    *,
    repository: InferenceCallRepository,
    publish_usage: UsagePublisher,
    uow: UnitOfWork,
) -> InferenceCall:
    return await _update_inference_call(
        call_id,
        lambda call: record_usage(call, usage, now=datetime.now(UTC)),
        repository=repository,
        publish_usage=publish_usage,
        uow=uow,
    )


async def complete_inference_call(
    call_id: UUID,
    result_key: str,
    *,
    actual_model: str | None = None,
    provider_request_id: str | None = None,
    usage: Usage | None = None,
    repository: InferenceCallRepository,
    publish_usage: UsagePublisher,
    uow: UnitOfWork,
) -> InferenceCall:
    return await _update_inference_call(
        call_id,
        lambda call: complete_call(
            call,
            result_key=result_key,
            actual_model=actual_model,
            provider_request_id=provider_request_id,
            usage=usage,
            now=datetime.now(UTC),
        ),
        repository=repository,
        publish_usage=publish_usage,
        uow=uow,
    )


async def fail_inference_call(
    call_id: UUID,
    failure_code: str,
    *,
    usage: Usage | None = None,
    repository: InferenceCallRepository,
    publish_usage: UsagePublisher,
    uow: UnitOfWork,
) -> InferenceCall:
    return await _update_inference_call(
        call_id,
        lambda call: fail_call(call, failure_code=failure_code, usage=usage, now=datetime.now(UTC)),
        repository=repository,
        publish_usage=publish_usage,
        uow=uow,
    )


async def mark_inference_unknown(
    call_id: UUID,
    *,
    repository: InferenceCallRepository,
    publish_usage: UsagePublisher,
    uow: UnitOfWork,
) -> InferenceCall:
    return await _update_inference_call(
        call_id,
        lambda call: mark_call_unknown(call, now=datetime.now(UTC)),
        repository=repository,
        publish_usage=publish_usage,
        uow=uow,
    )


async def abandon_unfinished_inference_calls(
    job_id: UUID,
    *,
    repository: InferenceCallRepository,
    publish_usage: UsagePublisher,
    uow: UnitOfWork,
) -> tuple[InferenceCall, ...]:
    """Закрывает незавершённые вызовы задачи, перешедшей в FAILED или CANCELLED.

    Вызывать только после остановки всех inference activities задачи.
    """

    now = datetime.now(UTC)
    abandoned: list[InferenceCall] = []

    for call in await repository.list_by_job(job_id):
        updated = abandon_call(call, now=now)
        if updated == call:
            continue

        if not await repository.update_versioned(updated, expected_revision=call.revision):
            raise InferenceRevisionConflictError(call.id, call.revision)

        await publish_usage(build_inference_usage_updated_event_from_call(updated))
        abandoned.append(updated)

    await uow.commit()

    return tuple(abandoned)


__all__ = [
    "abandon_unfinished_inference_calls",
    "complete_inference_call",
    "fail_inference_call",
    "mark_inference_unknown",
    "record_inference_usage",
    "register_provider_request",
    "reserve_inference_call",
]
