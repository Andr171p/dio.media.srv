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
from collections.abc import AsyncIterator, Sequence
from contextlib import asynccontextmanager
from pathlib import Path
from uuid import UUID

from ddf.application.storage import ObjectStorage, local_object, read_bytes

from src.application.audio import AudioChunk
from src.application.inference import (
    InferenceResponse,
    InferenceScope,
    InferenceStatus,
    InferenceTarget,
    tracking,
)
from src.application.inference.exceptions import InferenceCallConflictError
from src.application.inference.execution import execute_direct_inference
from src.application.inference.provider_errors import ProviderError
from src.application.inference.recovery import InferenceEnvelopeStore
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
from .exceptions import RecognitionResultUnavailableError
from .merging import merge_chunk_transcripts, validate_chunks
from .recognizer import AsyncSpeechRecognizer, SpeechRecognizer
from .routing import TranscriptionRoute, build_recognition_spec

logger = logging.getLogger(__name__)


def _recognition_step(target: RecognitionTarget) -> str:
    return f"transcribe:{target.chunk.index:06d}"


def _inference_target(job: ProcessingJob, target: RecognitionTarget, route: TranscriptionRoute) -> InferenceTarget:
    return InferenceTarget(
        job_id=job.id,
        step=_recognition_step(target),
        model=route.model,
        source_key=target.object_key,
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

    inference_target = _inference_target(job, target, route)

    envelope_store = InferenceEnvelopeStore[Transcript](storage, envelope_type=StoredRecognitionResponse)

    @asynccontextmanager
    async def prepare() -> AsyncIterator[Path]:
        if job.status != ProcessingStatus.RUNNING:
            raise ProcessingNotRunningError(job.id)

        recognizer.validate(spec, model=route.model.id)

        async with local_object(storage, target.object_key) as audio:
            yield audio

    async def invoke(audio: Path) -> InferenceResponse[Transcript]:
        return await recognizer.recognize(audio, spec, model=route.model.id, duration_ms=target.duration_ms)

    result = await execute_direct_inference(
        inference_target,
        prepare=prepare,
        invoke=invoke,
        envelope_store=envelope_store,
        scope=scope,
    )

    return RecognitionResultRef(chunk_index=target.chunk.index, call_id=result.call_id, object_key=result.object_key)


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

    invocation = _inference_target(job, target, route)

    if (call := await tracking.find_call(invocation, scope=scope)) is not None:
        tracking.validate_call(call, invocation)
        tracking.require_request_id(call)

        return call.id

    if job.status != ProcessingStatus.RUNNING:
        raise ProcessingNotRunningError(job.id)

    recognizer.validate(spec, model=route.model.id)

    async with local_object(storage, target.object_key) as audio:
        reservation = await tracking.reserve_call(invocation, scope=scope)

        call = reservation.call

        tracking.validate_call(call, invocation)

        if not reservation.acquired:
            tracking.require_request_id(call)
            return call.id

        try:
            request_id = await recognizer.submit(audio, spec, model=route.model.id)

        except ProviderError as error:
            await tracking.handle_submission_error(call, error, direct=False, scope=scope)
            raise

        await tracking.register_request(call.id, request_id, scope=scope)

    return call.id


async def check_recognition(call_id: UUID, *, recognizer: AsyncSpeechRecognizer, scope: InferenceScope) -> bool:
    """Проверяет состояние внешней операции."""

    call = await tracking.get_call(call_id, scope=scope)

    if call.status == InferenceStatus.SUCCEEDED:
        return True

    request_id = tracking.require_request_id(call)

    try:
        return await recognizer.is_ready(request_id)
    except ProviderError as error:
        await tracking.handle_operation_error(call, error, scope=scope)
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

    call = await tracking.get_call(call_id, scope=scope)

    route = TranscriptionRoute.model_validate(job.execution)
    invocation = _inference_target(job, target, route)

    envelope_store = InferenceEnvelopeStore[Transcript](storage, envelope_type=StoredRecognitionResponse)

    if (restored := await envelope_store.restore(call, invocation, scope=scope)) is None:
        request_id = tracking.require_request_id(call)

        spec = build_recognition_spec(TranscriptionSpec.model_validate(job.spec), route)

        try:
            response = await recognizer.get_result(request_id, spec, duration_ms=target.duration_ms)

        except ProviderError as error:
            await tracking.handle_operation_error(call, error, scope=scope)
            raise

        restored = await envelope_store.persist(call, invocation, response, scope=scope)

    return RecognitionResultRef(
        chunk_index=target.chunk.index,
        call_id=restored.call_id,
        object_key=restored.object_key,
    )


async def merge_transcripts(
    job: ProcessingJob,
    prepared: PreparedRecognition,
    results: Sequence[RecognitionResultRef],
    *,
    storage: ObjectStorage,
) -> str:
    """Объединяет результаты распознавания чанков."""

    spec = TranscriptionSpec.model_validate(job.spec)
    envelope_store = InferenceEnvelopeStore[Transcript](storage, envelope_type=StoredRecognitionResponse)

    targets = sorted(prepared.targets, key=lambda target: target.chunk.index)

    validate_chunks([target.chunk for target in targets], prepared.duration_ms)

    by_index = {result.chunk_index: result for result in results}
    expected = {target.chunk.index for target in targets}

    if len(by_index) != len(expected) or set(by_index) != expected:
        raise ValueError("Incomplete or duplicated recognition results")

    transcripts: list[tuple[AudioChunk, Transcript]] = []

    for target in targets:
        result = by_index[target.chunk.index]

        if (stored := await envelope_store.read(result.object_key, call_id=result.call_id)) is None:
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
    "merge_transcripts",
    "recognize_audio",
    "submit_recognition",
]
