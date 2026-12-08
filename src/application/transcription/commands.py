"""
Операции inference и публикации.

## Транзакционные границы

Одна application-команда распознавания не равна одной DB-транзакции.

Общий Flow:

1. Загрузка подготовленного аудио
   └── Источник: S3 → временный локальный файл

2. Резервирование inference
   └── Контекст: короткая DB-транзакция

3. Распознавание / Отправка
   └── Действие: внешний HTTP-вызов без открытой транзакции

4. Сохранение ответа
   └── Действие: условная запись JSON в S3

5. Завершение inference
   └── Контекст: короткая DB-транзакция + Outbox

"""

import logging
from collections.abc import Sequence
from uuid import UUID

from ddf.application.exceptions import NotFoundError
from ddf.application.storage import ObjectStorage, local_object, read_bytes

from src.application.audio import AudioChunk
from src.application.audio.validation import validate_chunks
from src.application.inference import (
    InferenceCall,
    InferenceReservation,
    InferenceResponse,
    InferenceScope,
    InferenceStatus,
    ModelRef,
)
from src.application.inference.commands import (
    complete_inference_call,
    fail_inference_call,
    mark_inference_unknown,
    record_inference_usage,
    register_provider_request,
    reserve_inference_call,
)
from src.application.inference.exceptions import InferenceCallConflictError, InferenceRecoveryRequiredError
from src.application.inference.provider_errors import ProviderError, ProviderErrorType
from src.application.processing.exceptions import ProcessingNotRunningError
from src.domain.processing import ProcessingJob, ProcessingStatus

from .dtos import (
    PreparedRecognition,
    RecognitionResultRef,
    RecognitionTarget,
    StoredRecognitionResponse,
    Transcript,
    TranscriptionSpec,
)
from .exceptions import RecognitionFailedError, RecognitionResultUnavailableError
from .merging import merge_chunk_transcripts
from .recognizer import AsyncSpeechRecognizer, SpeechRecognizer
from .routing import TranscriptionRoute, build_recognition_spec

logger = logging.getLogger(__name__)


def _recognition_step(target: RecognitionTarget) -> str:
    return f"transcribe:{target.chunk.index:06d}"


def _response_key(call: InferenceCall) -> str:
    return f"processing/{call.job_id}/inference/{call.id}/response.json"


async def _find_call(job: ProcessingJob, target: RecognitionTarget, *, scope: InferenceScope) -> InferenceCall | None:
    async with scope() as tx:
        return await tx.repository.find(job_id=job.id, step=_recognition_step(target), attempt=1)


async def _get_call(call_id: UUID, *, scope: InferenceScope) -> InferenceCall:
    async with scope() as tx:
        if (call := await tx.repository.get(call_id)) is None:
            raise NotFoundError(f"Inference call with ID {call_id} not found.")

        return call


async def _reserve_call(
    job: ProcessingJob,
    target: RecognitionTarget,
    model: ModelRef,
    *,
    scope: InferenceScope,
) -> InferenceReservation:
    if job.status != ProcessingStatus.RUNNING:
        raise ProcessingNotRunningError(job.id)

    async with scope() as tx:
        return await reserve_inference_call(
            job.id,
            _recognition_step(target),
            model,
            attempt=1,
            repository=tx.repository,
            publish_usage=tx.publish_usage,
            uow=tx.uow,
        )


def _validate_call(call: InferenceCall, job: ProcessingJob, target: RecognitionTarget, model: ModelRef) -> None:
    if call.job_id != job.id:
        raise InferenceCallConflictError(call.id, "job_id")

    if call.step != _recognition_step(target):
        raise InferenceCallConflictError(call.id, "step")

    if call.provider != model.provider or call.model != model.id:
        raise InferenceCallConflictError(call.id, "model")


def _require_request_id(call: InferenceCall) -> str:
    if call.status == InferenceStatus.FAILED:
        raise RecognitionFailedError(call.id)

    if call.provider_request_id is None:
        raise InferenceRecoveryRequiredError(call.id)

    return call.provider_request_id


async def _read_response(storage: ObjectStorage, key: str) -> StoredRecognitionResponse | None:
    """Чтение сохранённого ответа."""

    # noinspection PyBroadException
    try:
        data = await read_bytes(storage, key)
    except Exception:
        return None

    return StoredRecognitionResponse.model_validate_json(data)


async def _complete_response(
    call: InferenceCall,
    target: RecognitionTarget,
    stored: StoredRecognitionResponse,
    *,
    object_key: str,
    scope: InferenceScope,
) -> RecognitionResultRef:
    """Завершение сохранённого результата."""

    if stored.call_id != call.id or stored.job_id != call.job_id or stored.source_key != target.object_key:
        raise InferenceCallConflictError(call.id, "stored_response")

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

    return RecognitionResultRef(chunk_index=target.chunk.index, call_id=call.id, object_key=object_key)


async def _persist_response(
    call: InferenceCall,
    target: RecognitionTarget,
    response: InferenceResponse[Transcript],
    *,
    storage: ObjectStorage,
    scope: InferenceScope,
) -> RecognitionResultRef:
    """Сохранение полученного ответа.

    Если PostgreSQL временно недоступен, результат и Usage уже сохранены в S3.
    Если S3 недоступен, выполняем best-effort фиксацию Usage отдельно.
    """

    if (
        call.provider_request_id is not None
        and response.provider_request_id is not None
        and call.provider_request_id != response.provider_request_id
    ):
        raise InferenceCallConflictError(call.id, "provider_request_id")

    key = _response_key(call)

    stored = StoredRecognitionResponse(
        call_id=call.id,
        job_id=call.job_id,
        source_key=target.object_key,
        transcript=response.result,
        usage=response.usage,
        model=response.model,
        provider_request_id=response.provider_request_id or call.provider_request_id,
    )

    try:
        created = await storage.upload_if_absent(
            stored.model_dump_json().encode("utf-8"),
            key,
            "application/json",
        )

        if not created:
            if (existing := await _read_response(storage, key)) is None:
                raise RecognitionResultUnavailableError(call.id)

            if existing != stored:
                raise InferenceCallConflictError(call.id, "stored_response")

            stored = existing

    except Exception:
        # Inference уже произошёл. Даже при недоступности
        # storage стараемся сохранить известное потребление.
        if response.usage is not None:
            # noinspection PyBroadException
            try:
                async with scope() as tx:
                    await record_inference_usage(
                        call.id,
                        response.usage,
                        repository=tx.repository,
                        publish_usage=tx.publish_usage,
                        uow=tx.uow,
                    )
            except Exception:
                logger.warning("Failed to persist inference usage", extra={"call_id": str(call.id)})

        raise

    return await _complete_response(call, target, stored, object_key=key, scope=scope)


async def _restore_response(
    call: InferenceCall,
    target: RecognitionTarget,
    *,
    storage: ObjectStorage,
    scope: InferenceScope,
) -> RecognitionResultRef | None:
    if call.status == InferenceStatus.FAILED:
        raise RecognitionFailedError(call.id)

    key = call.result_key or _response_key(call)

    if (stored := await _read_response(storage, key)) is None:
        if call.status == InferenceStatus.SUCCEEDED:
            raise RecognitionResultUnavailableError(call.id)

        return None

    return await _complete_response(call, target, stored, object_key=key, scope=scope)


async def _handle_submission_error(
    call: InferenceCall,
    error: ProviderError,
    *,
    direct: bool,
    scope: InferenceScope,
) -> None:
    """Обработка ошибок отправки."""

    if direct and error.request_id is not None:
        async with scope() as tx:
            await register_provider_request(
                call.id,
                error.request_id,
                repository=tx.repository,
                publish_usage=tx.publish_usage,
                uow=tx.uow,
            )

    async with scope() as tx:
        if error.error_type in {ProviderErrorType.REJECTED, ProviderErrorType.OPERATION_FAILED}:
            await fail_inference_call(
                call.id,
                str(error.code or error.error_type.value),
                repository=tx.repository,
                publish_usage=tx.publish_usage,
                uow=tx.uow,
            )

        else:
            await mark_inference_unknown(call.id, repository=tx.repository, publish_usage=tx.publish_usage, uow=tx.uow)


async def _fail_recognition(call: InferenceCall, error: ProviderError, *, scope: InferenceScope) -> None:
    async with scope() as tx:
        await fail_inference_call(
            call.id,
            str(error.code or error.error_type.value),
            repository=tx.repository,
            publish_usage=tx.publish_usage,
            uow=tx.uow,
        )


async def recognize_audio(
    job: ProcessingJob,
    target: RecognitionTarget,
    *,
    recognizer: SpeechRecognizer,
    storage: ObjectStorage,
    scope: InferenceScope,
) -> RecognitionResultRef:
    """Выполняет одну логическую попытку распознавания."""

    route = TranscriptionRoute.model_validate(job.execution)
    spec = TranscriptionSpec.model_validate(job.spec)
    spec = build_recognition_spec(spec, route)

    if (call := await _find_call(job, target, scope=scope)) is not None:
        _validate_call(call, job, target, route.model)

        restored = await _restore_response(call, target, storage=storage, scope=scope)

        if restored is not None:
            return restored

        raise InferenceRecoveryRequiredError(call.id)

    recognizer.validate(spec, model=route.model.id)

    async with local_object(storage, target.object_key) as audio:
        reservation = await _reserve_call(job, target, route.model, scope=scope)

        call = reservation.call

        if not reservation.acquired:
            _validate_call(call, job, target, route.model)

            restored = await _restore_response(call, target, storage=storage, scope=scope)

            if restored is not None:
                return restored

            raise InferenceRecoveryRequiredError(call.id)

        try:
            response = await recognizer.recognize(audio, spec, model=route.model.id, duration_ms=target.duration_ms)

        except ProviderError as error:
            await _handle_submission_error(call, error, direct=True, scope=scope)
            raise

    return await _persist_response(call, target, response, storage=storage, scope=scope)


async def submit_recognition(
    job: ProcessingJob,
    target: RecognitionTarget,
    *,
    recognizer: AsyncSpeechRecognizer,
    storage: ObjectStorage,
    scope: InferenceScope,
) -> UUID:
    """Создаёт внешнюю операцию распознавания и возвращает идентификатор inference."""

    route = TranscriptionRoute.model_validate(job.execution)
    spec = TranscriptionSpec.model_validate(job.spec)
    spec = build_recognition_spec(spec, route)

    if (call := await _find_call(job, target, scope=scope)) is not None:
        _validate_call(call, job, target, route.model)
        _require_request_id(call)

        return call.id

    recognizer.validate(spec, model=route.model.id)

    async with local_object(storage, target.object_key) as audio:
        reservation = await _reserve_call(job, target, route.model, scope=scope)

        call = reservation.call

        if not reservation.acquired:
            _validate_call(call, job, target, route.model)
            _require_request_id(call)

            return call.id

        try:
            request_id = await recognizer.submit(audio, spec, model=route.model.id)
        except ProviderError as error:
            await _handle_submission_error(call, error, direct=False, scope=scope)
            raise

        async with scope() as tx:
            await register_provider_request(
                call.id,
                request_id,
                repository=tx.repository,
                publish_usage=tx.publish_usage,
                uow=tx.uow,
            )

    return call.id


async def check_recognition(call_id: UUID, *, recognizer: AsyncSpeechRecognizer, scope: InferenceScope) -> bool:
    """Проверяет состояние внешней операции."""

    call = await _get_call(call_id, scope=scope)

    if call.status == InferenceStatus.SUCCEEDED:
        return True

    request_id = _require_request_id(call)

    try:
        return await recognizer.is_ready(request_id)
    except ProviderError as error:
        if error.error_type == ProviderErrorType.OPERATION_FAILED:
            await _fail_recognition(call, error, scope=scope)

        raise


async def collect_recognition(
    job: ProcessingJob,
    call_id: UUID,
    target: RecognitionTarget,
    *,
    recognizer: AsyncSpeechRecognizer,
    storage: ObjectStorage,
    scope: InferenceScope,
) -> RecognitionResultRef:
    """Получает и сохраняет результат внешней операции."""

    call = await _get_call(call_id, scope=scope)

    route = TranscriptionRoute.model_validate(job.execution)

    _validate_call(call, job, target, route.model)

    restored = await _restore_response(call, target, storage=storage, scope=scope)

    if restored is not None:
        return restored

    request_id = _require_request_id(call)

    spec = TranscriptionSpec.model_validate(job.spec)
    spec = build_recognition_spec(spec, route)

    try:
        response = await recognizer.get_result(request_id, spec, duration_ms=target.duration_ms)

    except ProviderError as error:
        if error.error_type == ProviderErrorType.OPERATION_FAILED:
            await _fail_recognition(call, error, scope=scope)

        raise

    return await _persist_response(call, target, response, storage=storage, scope=scope)


async def merge_transcript(
    job: ProcessingJob,
    prepared: PreparedRecognition,
    results: Sequence[RecognitionResultRef],
    *,
    storage: ObjectStorage,
) -> str:
    """Объединяет результаты распознавания чанков."""

    spec = TranscriptionSpec.model_validate(job.spec)

    targets = sorted(prepared.targets, key=lambda target: target.chunk.index)

    validate_chunks([target.chunk for target in targets], prepared.duration_ms)

    by_index = {result.chunk_index: result for result in results}
    expected = {target.chunk.index for target in targets}

    if len(by_index) != len(expected) or set(by_index) != expected:
        raise ValueError("Incomplete or duplicated recognition results")

    transcripts: list[tuple[AudioChunk, Transcript]] = []

    for target in targets:
        result = by_index[target.chunk.index]

        if (stored := await _read_response(storage, result.object_key)) is None:
            raise RecognitionResultUnavailableError(result.call_id)

        if stored.call_id != result.call_id or stored.job_id != job.id or stored.source_key != target.object_key:
            raise InferenceCallConflictError(result.call_id, "recognition_result")

        if stored.transcript.duration_ms != target.duration_ms:
            raise ValueError("Transcript duration mismatch")

        transcripts.append((target.chunk, stored.transcript))

    transcript = merge_chunk_transcripts(transcripts, spec=spec, duration_ms=prepared.duration_ms)

    object_key = f"processing/{job.id}/result/transcript.json"

    created = await storage.upload_if_absent(
        transcript.model_dump_json().encode("utf-8"),
        object_key,
        "application/json",
    )

    if not created:
        existing = Transcript.model_validate_json(await read_bytes(storage, object_key, max_bytes=64 * 1024 * 1024))

        if existing != transcript:
            raise ValueError("Conflicting merged transcript")

    return object_key


__all__ = [
    "check_recognition",
    "collect_recognition",
    "merge_transcript",
    "recognize_audio",
    "submit_recognition",
]
