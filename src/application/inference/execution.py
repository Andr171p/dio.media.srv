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

from pydantic import BaseModel

from .dtos import InferenceResponse, InferenceResultRef, InferenceTarget
from .exceptions import InferenceRecoveryRequiredError
from .provider_errors import ProviderError
from .recovery import InferenceEnvelopeStore
from .scopes import InferenceScope
from .tracking import find_call, handle_submission_error, reserve_call, validate_call


async def execute_direct_inference[T, R: BaseModel](
    target: InferenceTarget,
    *,
    prepare: Callable[[], AbstractAsyncContextManager[T]],
    invoke: Callable[[T], Awaitable[InferenceResponse[R]]],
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
            response = await invoke(prepared)
        except ProviderError as error:
            await handle_submission_error(call, error, direct=True, scope=scope)
            raise

        return await envelope_store.persist(call, target, response, scope=scope)


__all__ = ["execute_direct_inference"]
