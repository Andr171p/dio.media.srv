import logging
from uuid import UUID

from ddf.application.exceptions import NotFoundError
from ddf.application.storage import ObjectStorage, read_bytes
from pydantic import BaseModel, ValidationError

from .calls import InferenceCall, InferenceStatus
from .commands import complete_inference_call, record_inference_usage
from .dtos import InferenceResponse, InferenceResultRef, InferenceTarget, StoredInferenceResponse
from .exceptions import (
    InferenceCallConflictError,
    InferenceCallFailedError,
    InferenceRecoveryRequiredError,
    InferenceResultTooLargeError,
    InferenceResultUnavailableError,
)
from .keys import build_inference_result_key
from .scopes import InferenceScope
from .tracking import validate_call
from .usage import Usage

logger = logging.getLogger(__name__)


def _validate_stored[R: BaseModel](
    call: InferenceCall,
    target: InferenceTarget,
    stored: StoredInferenceResponse[R],
) -> None:
    validate_call(call, target)

    if stored.call_id != call.id or stored.job_id != call.job_id or stored.source_key != target.source_key:
        raise InferenceCallConflictError(call.id, "stored_response")

    if (
        call.provider_request_id is not None
        and stored.provider_request_id is not None
        and call.provider_request_id != stored.provider_request_id
    ):
        raise InferenceCallConflictError(call.id, "provider_request_id")


def _result_key(call: InferenceCall) -> str:
    key = build_inference_result_key(call.job_id, call.id)

    if call.result_key is not None and call.result_key != key:
        raise InferenceCallConflictError(call.id, "result_key")

    return key


async def _complete[R: BaseModel](
    call: InferenceCall,
    target: InferenceTarget,
    stored: StoredInferenceResponse[R],
    *,
    object_key: str,
    scope: InferenceScope,
) -> InferenceResultRef:
    _validate_stored(call, target, stored)

    async with scope() as tx:
        await complete_inference_call(
            call.id,
            object_key,
            actual_model=stored.model,
            provider_request_id=stored.provider_request_id,
            usage=stored.usage,
            repository=tx.repository,
            publish_usage=tx.publish_usage,
            uow=tx.uow,
        )

    return InferenceResultRef(call_id=call.id, object_key=object_key)


async def _record_usage_best_effort(call_id: UUID, usage: Usage | None, *, scope: InferenceScope) -> None:
    if usage is None:
        return

    # noinspection PyBroadException
    try:
        async with scope() as tx:
            await record_inference_usage(
                call_id,
                usage,
                repository=tx.repository,
                publish_usage=tx.publish_usage,
                uow=tx.uow,
            )
    except Exception:
        logger.warning("Failed to persist inference usage", extra={"call_id": str(call_id)})


class InferenceEnvelopeStore[R: BaseModel]:
    def __init__(
        self,
        storage: ObjectStorage,
        *,
        envelope_type: type[StoredInferenceResponse[R]],
        max_bytes: int = 64 * 1024 * 1024,
    ) -> None:
        if max_bytes < 0:
            raise ValueError("Result size limit must be positive")

        self._storage = storage
        self._envelope_type = envelope_type
        self._max_bytes = max_bytes

    async def read(self, key: str, *, call_id: UUID) -> StoredInferenceResponse[R] | None:
        """Возвращает None исключительно при отсутствии объекта."""

        try:
            data = await read_bytes(self._storage, key, max_bytes=self._max_bytes)
        except NotFoundError:
            return None

        try:
            return self._envelope_type.model_validate_json(data)
        except ValidationError:
            raise InferenceCallConflictError(call_id, "invalid_stored_response") from None

    async def persist(
        self,
        call: InferenceCall,
        target: InferenceTarget,
        response: InferenceResponse[R],
        *,
        scope: InferenceScope,
    ) -> InferenceResultRef:
        validate_call(call, target)

        if (
            call.provider_request_id is not None
            and response.provider_request_id is not None
            and call.provider_request_id != response.provider_request_id
        ):
            raise InferenceCallConflictError(call.id, "provider_request_id")

        key = _result_key(call)

        stored = self._envelope_type(
            call_id=call.id,
            job_id=call.job_id,
            source_key=target.source_key,
            result=response.result,
            usage=response.usage,
            model=response.model,
            provider_request_id=response.provider_request_id or call.provider_request_id,
        )

        try:
            content = stored.model_dump_json(by_alias=True).encode("utf-8")

            if len(content) > self._max_bytes:
                raise InferenceResultTooLargeError(call.id)

            created = await self._storage.upload_if_absent(content, key, "application/json")

            if not created:
                if (existing := await self.read(key, call_id=call.id)) is None:
                    raise InferenceResultUnavailableError(call.id)

                _validate_stored(call, target, existing)

                if existing != stored:
                    raise InferenceCallConflictError(call.id, "stored_response")

                stored = existing

        except InferenceCallConflictError:
            # Не объединяем usage потенциально несовместимых ответов.
            raise

        except Exception:
            await _record_usage_best_effort(call.id, response.usage, scope=scope)
            raise

        return await _complete(call, target, stored, object_key=key, scope=scope)

    async def restore(
        self,
        call: InferenceCall,
        target: InferenceTarget,
        *,
        scope: InferenceScope,
    ) -> InferenceResultRef | None:
        validate_call(call, target)

        if call.status == InferenceStatus.FAILED:
            raise InferenceCallFailedError(call.id)

        key = _result_key(call)

        if (stored := await self.read(key, call_id=call.id)) is None:
            if call.status == InferenceStatus.SUCCEEDED:
                raise InferenceResultUnavailableError(call.id)

            return None

        return await _complete(call, target, stored, object_key=key, scope=scope)

    async def read_completed(self, call: InferenceCall, target: InferenceTarget) -> StoredInferenceResponse[R]:
        """Чтения завершённого результата без изменения его состояния."""

        validate_call(call, target)

        if call.status == InferenceStatus.FAILED:
            raise InferenceCallFailedError(call.id)

        if call.status != InferenceStatus.SUCCEEDED:
            raise InferenceRecoveryRequiredError(call.id)

        key = _result_key(call)

        if call.result_key is None:
            raise InferenceResultUnavailableError(call.id)

        if (stored := await self.read(key, call_id=call.id)) is None:
            raise InferenceResultUnavailableError(call.id)

        _validate_stored(call, target, stored)

        return stored


__all__ = ["InferenceEnvelopeStore"]
