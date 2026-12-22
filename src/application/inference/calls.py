from typing import Any

from dataclasses import dataclass, replace
from datetime import UTC, datetime
from enum import StrEnum
from uuid import UUID

from .exceptions import InferenceCallConflictError, InvalidInferenceStateError
from .usage import Usage, merge_usage

ABANDONED_FAILURE_CODE = "abandoned"


class InferenceStatus(StrEnum):
    RUNNING = "running"
    SUCCEEDED = "succeeded"
    FAILED = "failed"
    UNKNOWN = "unknown"

    @property
    def is_terminal(self) -> bool:
        return self in {self.SUCCEEDED, self.FAILED}


@dataclass(frozen=True, slots=True, kw_only=True)
class InferenceCall:
    """Одна логическая попытка выполнения inference локальной или облачной модели."""

    id: UUID
    created_at: datetime
    updated_at: datetime

    job_id: UUID
    step: str
    attempt: int = 1

    provider: str
    model: str
    actual_model: str | None = None

    status: InferenceStatus

    provider_request_id: str | None = None
    result_key: str | None = None

    usage: Usage | None = None
    finished_at: datetime | None = None
    failure_code: str | None = None

    revision: int = 1


def _evolve(call: InferenceCall, *, now: datetime, **changes: Any) -> InferenceCall:
    """Создаёт новую revision только при фактическом изменении.

    Позволяет избежать увеличения revision при повторном выполнении идентичной команды
    """

    updated = replace(call, **changes)

    if updated == call:
        return call

    return replace(updated, updated_at=now, revision=call.revision + 1)


def _merge_fact[T](current: T | None, incoming: T | None, *, call_id: UUID, field: str) -> T | None:
    """Дополняет ранее известный факт, не перезаписывая его."""

    if incoming is None:
        return current

    if current is not None and current != incoming:
        raise InferenceCallConflictError(call_id, field)

    return incoming


def attach_provider_request(call: InferenceCall, provider_request_id: str, *, now: datetime) -> InferenceCall:
    """Регистрирует внешнюю операцию."""

    if not provider_request_id.strip():
        raise ValueError("Provider request ID is required")

    request_id = _merge_fact(
        call.provider_request_id,
        provider_request_id,
        call_id=call.id,
        field="provider_request_id",
    )

    if call.status.is_terminal:
        if call.provider_request_id == request_id:
            return call

        raise InvalidInferenceStateError(call.id)

    status = call.status

    if call.status == InferenceStatus.UNKNOWN and call.provider_request_id is None:
        status = InferenceStatus.RUNNING

    return _evolve(call, now=now, provider_request_id=request_id, status=status)


def record_usage(call: InferenceCall, usage: Usage, *, now: datetime) -> InferenceCall:
    """Фиксирует факт потребления."""
    return _evolve(call, now=now, usage=merge_usage(call.usage, usage))


def complete_call(
    call: InferenceCall,
    *,
    result_key: str,
    actual_model: str | None = None,
    provider_request_id: str | None = None,
    usage: Usage | None = None,
    now: datetime | None = None,
) -> InferenceCall:
    """Успешно завершает inference вызов.

    Этот метод обеспечивает, что:
     - повторное завершение с идентичными данными идемпотентно;
     - ранее сохранённый ``provider_request_id`` не будет затёрт значением None;
     - известное ``Usage`` не теряется;
     - сохраняется ``result_key``;
     - разрешено завершение UNKNOWN, если получен достоверный результат;
     - ``finished_at`` не меняется при повторных вызовах.

    Обязательный инвариант: к моменту вызова ``complete_inference_call()`` объект по ``result_key``
    уже должен быть надёжно сохранён.
    """

    if not result_key.strip():
        raise ValueError("Result key is required")

    if call.status == InferenceStatus.FAILED:
        raise InvalidInferenceStateError(call.id)

    return _evolve(
        call,
        now=now or datetime.now(UTC),
        status=InferenceStatus.SUCCEEDED,
        result_key=_merge_fact(call.result_key, result_key, call_id=call.id, field="result_key"),
        actual_model=_merge_fact(call.actual_model, actual_model, call_id=call.id, field="actual_model"),
        provider_request_id=_merge_fact(
            call.provider_request_id,
            provider_request_id,
            call_id=call.id,
            field="provider_request_id",
        ),
        usage=merge_usage(call.usage, usage),
        finished_at=call.finished_at or now,
    )


def fail_call(
    call: InferenceCall,
    *,
    now: datetime,
    failure_code: str,
    usage: Usage | None = None,
) -> InferenceCall:
    """Фиксирует подтверждённую ошибку."""

    if not failure_code.strip():
        raise ValueError("Failure code is required")

    if call.status == InferenceStatus.SUCCEEDED:
        raise InvalidInferenceStateError(call.id)

    return _evolve(
        call,
        now=now,
        status=InferenceStatus.FAILED,
        failure_code=_merge_fact(
            call.failure_code,
            failure_code,
            call_id=call.id,
            field="failure_code",
        ),
        usage=merge_usage(call.usage, usage),
        finished_at=call.finished_at or now,
    )


def mark_call_unknown(call: InferenceCall, *, now: datetime) -> InferenceCall:
    """Получен неопределённый результат."""

    if call.status.is_terminal:
        return call

    return _evolve(call, now=now, status=InferenceStatus.UNKNOWN)


def abandon_call(call: InferenceCall, *, now: datetime) -> InferenceCall:
    """Закрывает вызов, результат которого уже никто не заберёт: задача завершилась без него.

    ``provider_request_id`` и ``usage`` сохраняются для сверки с провайдером.
    """

    if call.status.is_terminal:
        return call

    return _evolve(
        call,
        now=now,
        status=InferenceStatus.FAILED,
        failure_code=call.failure_code or ABANDONED_FAILURE_CODE,
        finished_at=call.finished_at or now,
    )


__all__ = [
    "ABANDONED_FAILURE_CODE",
    "InferenceCall",
    "InferenceStatus",
    "abandon_call",
    "attach_provider_request",
    "complete_call",
    "fail_call",
    "mark_call_unknown",
    "record_usage",
]
