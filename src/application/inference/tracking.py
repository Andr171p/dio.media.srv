"""Операции с короткими транзакциями для отслеживания inference."""

from uuid import UUID

from ddf.application.utils import get_or_raise_not_found

from .calls import InferenceCall, InferenceStatus
from .commands import fail_inference_call, mark_inference_unknown, register_provider_request, reserve_inference_call
from .dtos import InferenceTarget
from .exceptions import InferenceCallConflictError, InferenceCallFailedError, InferenceRecoveryRequiredError
from .provider_errors import ProviderError, ProviderErrorType
from .repositories import InferenceReservation
from .scopes import InferenceScope


async def find_call(target: InferenceTarget, *, scope: InferenceScope) -> InferenceCall | None:
    async with scope() as tx:
        return await tx.repository.find(job_id=target.job_id, step=target.step, attempt=target.attempt)


async def get_call(call_id: UUID, *, scope: InferenceScope) -> InferenceCall:
    async with scope() as tx:
        return await get_or_raise_not_found(tx.repository.get, call_id, InferenceCall)


async def reserve_call(target: InferenceTarget, *, scope: InferenceScope) -> InferenceReservation:
    async with scope() as tx:
        return await reserve_inference_call(
            target.job_id,
            target.step,
            target.model,
            attempt=target.attempt,
            repository=tx.repository,
            publish_usage=tx.publish_usage,
            uow=tx.uow,
        )


def validate_call(call: InferenceCall, target: InferenceTarget) -> None:
    if call.job_id != target.job_id:
        raise InferenceCallConflictError(call.id, "job_id")

    if call.step != target.step:
        raise InferenceCallConflictError(call.id, "step")

    if call.attempt != target.attempt:
        raise InferenceCallConflictError(call.id, "attempt")

    if call.provider != target.model.provider or call.model != target.model.id:
        raise InferenceCallConflictError(call.id, "model")


def require_request_id(call: InferenceCall) -> str:
    if call.status == InferenceStatus.FAILED:
        raise InferenceCallFailedError(call.id)

    if call.provider_request_id is None:
        raise InferenceRecoveryRequiredError(call.id)

    return call.provider_request_id


async def register_request(call_id: UUID, request_id: str, *, scope: InferenceScope) -> InferenceCall:
    async with scope() as tx:
        return await register_provider_request(
            call_id,
            request_id,
            repository=tx.repository,
            publish_usage=tx.publish_usage,
            uow=tx.uow,
        )


async def fail_call(call_id: UUID, failure_code: str, *, scope: InferenceScope) -> InferenceCall:
    async with scope() as tx:
        return await fail_inference_call(
            call_id,
            failure_code,
            repository=tx.repository,
            publish_usage=tx.publish_usage,
            uow=tx.uow,
        )


async def mark_unknown(call_id: UUID, *, scope: InferenceScope) -> InferenceCall:
    async with scope() as tx:
        return await mark_inference_unknown(
            call_id,
            repository=tx.repository,
            publish_usage=tx.publish_usage,
            uow=tx.uow,
        )


async def handle_submission_error(
    call: InferenceCall,
    error: ProviderError,
    *,
    direct: bool,
    scope: InferenceScope,
) -> None:
    """Фиксирует результат неуспешной отправки."""

    if direct and error.request_id is not None:
        await register_request(call.id, error.request_id, scope=scope)

    if error.error_type in {
        ProviderErrorType.REJECTED,
        ProviderErrorType.OPERATION_FAILED,
        ProviderErrorType.UNAVAILABLE,
    }:
        await fail_call(call.id, error.code or error.error_type.value, scope=scope)
    else:
        await mark_unknown(call.id, scope=scope)


async def handle_operation_error(call: InferenceCall, error: ProviderError, *, scope: InferenceScope) -> None:
    """Обрабатывает ошибки polling и collection."""

    if error.error_type == ProviderErrorType.OPERATION_FAILED:
        await fail_call(call.id, error.code or error.error_type.value, scope=scope)


__all__ = [
    "fail_call",
    "find_call",
    "get_call",
    "handle_operation_error",
    "handle_submission_error",
    "mark_unknown",
    "register_request",
    "require_request_id",
    "reserve_call",
    "validate_call",
]
