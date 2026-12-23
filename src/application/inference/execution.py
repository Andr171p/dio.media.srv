"""
Модуль реализует логику работы исполнителя (executor) для обработки inference вызовов.

Как работает executor:

                             ┌──────────────────────┐
                             │  Find existing call  │
                             └──────────┬───────────┘
                                        │
                 ┌──────────────────────┴──────────────────────┐
                 │                                             │
           [Not found]                                     [Found]
                 │                                             │
                 ▼                                             ▼
        ┌─────────────────┐                           ┌─────────────────┐
        │  Prepare input  │                           │ Restore checkpoint│
        └────────┬────────┘                           └────────┬────────┘
                 │                                             │
                 ▼                                             ▼
        ┌─────────────────┐                           ┌─────────────────┐
        │ Atomic reserve  │───────[Lost]─────────────▶│ Return / recovery│
        └────────┬────────┘                           │      error      │
                 │                                    └─────────────────┘
            [Acquired]
                 │
                 ▼
        ┌─────────────────┐       ┌───────────────────────────┐
        │  Invoke model   │──────▶│        Provider error     │
        └────────┬────────┘       │  Record failure / unknown │
                 │                └───────────────────────────┘
                 ▼
        ┌─────────────────┐
        │Persist checkpoint│
        └────────┬────────┘
                 │
                 ▼
        ┌─────────────────┐
        │  Complete call  │
        └─────────────────┘

Примечание:
 - Только успешное атомарное резервирование дает право на новый inference.
 - Все остальные пути используют recovery или возвращают ошибку.

Executor не инкрементирует attempt, не выбирает fallback provider и не решает,
сколько дополнительных ресурсов разрешено потратить. Это ответственность вышестоящего orchestration flow.
"""

from collections.abc import Awaitable, Callable
from contextlib import AbstractAsyncContextManager
from uuid import UUID

from pydantic import BaseModel

from .calls import InferenceStatus
from .dtos import InferenceResponse, InferenceResultRef, InferenceTarget
from .exceptions import InferenceRecoveryRequiredError
from .provider_errors import ProviderError
from .recovery import InferenceEnvelopeStore
from .scopes import InferenceScope
from .tracking import (
    find_call,
    get_call,
    handle_operation_error,
    handle_submission_error,
    register_request,
    require_request_id,
    reserve_call,
    validate_call,
)


async def execute_direct_inference[T, R: BaseModel](
    target: InferenceTarget,
    *,
    prepare: Callable[[], AbstractAsyncContextManager[T]],
    execute: Callable[[T], Awaitable[InferenceResponse[R]]],
    envelope_store: InferenceEnvelopeStore[R],
    scope: InferenceScope,
) -> InferenceResultRef:
    """Выполняет одну логическую попытку direct inference.

    Повторный запуск с тем же target может восстановить
    сохранённый результат, но не инициирует второй вызов модели.
    """

    # Fast recovery path: не загружаем исходное медиа.
    if (call := await find_call(target, scope=scope)) is not None:
        if (restored := await envelope_store.restore(call, target, scope=scope)) is not None:
            return restored

        raise InferenceRecoveryRequiredError(call.id)

    # Подготовка входа происходит до резервирования.
    async with prepare() as prepared:
        reservation = await reserve_call(target, scope=scope)

        call = reservation.call

        validate_call(call, target)

        # За время подготовки другой worker мог зарезервировать тот же inference.
        # Защита от потенциального race condition.
        if not reservation.acquired:
            if (restored := await envelope_store.restore(call, target, scope=scope)) is not None:
                return restored

            raise InferenceRecoveryRequiredError(call.id)

        try:
            response = await execute(prepared)
        except ProviderError as error:
            await handle_submission_error(call, error, direct=True, scope=scope)
            raise

        return await envelope_store.persist(call, target, response, scope=scope)


async def submit_async_inference[T](
    target: InferenceTarget,
    *,
    prepare: Callable[[], AbstractAsyncContextManager[T]],
    submit: Callable[[T], Awaitable[str]],
    scope: InferenceScope,
) -> UUID:
    if (call := await find_call(target, scope=scope)) is not None:
        validate_call(call, target)
        require_request_id(call)
        return call.id

    async with prepare() as prepared:
        reservation = await reserve_call(target, scope=scope)
        call = reservation.call
        validate_call(call, target)

        if not reservation.acquired:
            require_request_id(call)
            return call.id

        try:
            request_id = await submit(prepared)
        except ProviderError as error:
            await handle_submission_error(call, error, direct=False, scope=scope)
            raise

        await register_request(call.id, request_id, scope=scope)
        return call.id


async def check_async_inference(
    call_id: UUID,
    *,
    is_ready: Callable[[str], Awaitable[bool]],
    scope: InferenceScope,
    expected_target: InferenceTarget | None = None,
) -> bool:
    call = await get_call(call_id, scope=scope)

    if expected_target is not None:
        validate_call(call, expected_target)

    if call.status == InferenceStatus.SUCCEEDED:
        return True

    request_id = require_request_id(call)

    try:
        return await is_ready(request_id)
    except ProviderError as error:
        await handle_operation_error(call, error, scope=scope)
        raise


async def collect_async_inference[R: BaseModel](
    call_id: UUID,
    target: InferenceTarget,
    *,
    fetch: Callable[[str], Awaitable[InferenceResponse[R]]],
    envelope_store: InferenceEnvelopeStore[R],
    scope: InferenceScope,
) -> InferenceResultRef:
    call = await get_call(call_id, scope=scope)

    if (restored := await envelope_store.restore(call, target, scope=scope)) is not None:
        return restored

    request_id = require_request_id(call)

    try:
        response = await fetch(request_id)
    except ProviderError as error:
        await handle_operation_error(call, error, scope=scope)
        raise

    return await envelope_store.persist(call, target, response, scope=scope)


__all__ = ["check_async_inference", "collect_async_inference", "execute_direct_inference", "submit_async_inference"]
