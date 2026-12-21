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
from functools import partial
from pathlib import Path
from uuid import UUID

from ddf.application.storage import ObjectStorage, local_object, read_bytes

from src.application.audio import AudioChunk
from src.application.inference import InferenceScope
from src.application.inference.exceptions import InferenceCallConflictError
from src.application.inference.execution import (
    check_async_inference,
    collect_async_inference,
    execute_direct_inference,
    submit_async_inference,
)
from src.application.inference.recovery import InferenceEnvelopeStore
from src.application.processing.exceptions import ProcessingNotRunningError
from src.domain.processing import ProcessingJob, ProcessingStatus

from .dtos import (
    PreparedRecognition,
    RecognitionResultRef,
    RecognitionTarget,
    RecognitionTask,
    StoredRecognitionResponse,
    Transcript,
    TranscriptionSpec,
    build_recognition_task,
)
from .exceptions import RecognitionResultUnavailableError
from .merging import merge_chunk_transcripts, validate_chunks
from .recognizer import AsyncSpeechRecognizer, SpeechRecognizer
from .routing import TranscriptionRoute

logger = logging.getLogger(__name__)

_MAX_TRANSCRIPT_BYTES = 64 * 1024 * 1024


def _recognition_step(target: RecognitionTarget) -> str:
    return f"transcribe:{target.chunk.index:06d}"


def _envelope_store(storage: ObjectStorage) -> InferenceEnvelopeStore[Transcript]:
    return InferenceEnvelopeStore[Transcript](storage, envelope_type=StoredRecognitionResponse)


async def execute_recognition(
    task: RecognitionTask,
    *,
    recognizer: SpeechRecognizer,
    storage: ObjectStorage,
    scope: InferenceScope,
) -> RecognitionResultRef:
    """Переиспользуемая задача на распознавание аудио на capability-уровне."""

    @asynccontextmanager
    async def prepare() -> AsyncIterator[Path]:
        recognizer.validate(task.spec, model=task.target.model.id)
        async with local_object(storage, task.chunk_target.object_key, max_bytes=task.max_source_bytes) as audio:
            yield audio

    ref = await execute_direct_inference(
        task.target,
        prepare=prepare,
        execute=partial(
            recognizer.recognize,
            spec=task.spec,
            model=task.target.model.id,
            duration_ms=task.chunk_target.duration_ms,
        ),
        envelope_store=_envelope_store(storage),
        scope=scope,
    )
    return RecognitionResultRef(
        chunk_index=task.chunk_target.chunk.index,
        call_id=ref.call_id,
        object_key=ref.object_key,
    )


async def execute_recognition_submit(
    task: RecognitionTask,
    *,
    recognizer: AsyncSpeechRecognizer,
    storage: ObjectStorage,
    scope: InferenceScope,
) -> UUID:
    @asynccontextmanager
    async def prepare() -> AsyncIterator[Path]:
        recognizer.validate(task.spec, model=task.target.model.id)
        async with local_object(storage, task.chunk_target.object_key, max_bytes=task.max_source_bytes) as audio:
            yield audio

    return await submit_async_inference(
        task.target,
        prepare=prepare,
        submit=partial(recognizer.submit, spec=task.spec, model=task.target.model.id),
        scope=scope,
    )


async def execute_recognition_check(call_id: UUID, *, recognizer: AsyncSpeechRecognizer, scope: InferenceScope) -> bool:
    return await check_async_inference(call_id, is_ready=recognizer.is_ready, scope=scope)


async def execute_recognition_collect(
    call_id: UUID,
    task: RecognitionTask,
    *,
    recognizer: AsyncSpeechRecognizer,
    storage: ObjectStorage,
    scope: InferenceScope,
) -> RecognitionResultRef:
    ref = await collect_async_inference(
        call_id,
        task.target,
        fetch=partial(recognizer.get_result, spec=task.spec, duration_ms=task.chunk_target.duration_ms),
        envelope_store=_envelope_store(storage),
        scope=scope,
    )
    return RecognitionResultRef(
        chunk_index=task.chunk_target.chunk.index,
        call_id=ref.call_id,
        object_key=ref.object_key,
    )


async def assemble_transcript(
    job_id: UUID,
    prepared: PreparedRecognition,
    results: Sequence[RecognitionResultRef],
    *,
    spec: TranscriptionSpec,
    output_key: str,
    storage: ObjectStorage,
    offset_ms: int = 0,
) -> str:
    """Склеивает результаты чанков в целевой S3 key (не зависит от operation='transcribe')."""

    envelope_store = _envelope_store(storage)
    targets = sorted(prepared.targets, key=lambda t: t.chunk.index)
    validate_chunks([target.chunk for target in targets], prepared.duration_ms)

    by_index = {result.chunk_index: result for result in results}
    expected = {target.chunk.index for target in targets}

    if len(by_index) != len(expected) or set(by_index) != expected:
        raise ValueError("Incomplete or duplicated recognition results")

    transcripts: list[tuple[AudioChunk, Transcript]] = []

    for target in targets:
        res = by_index[target.chunk.index]

        if (stored := await envelope_store.read(res.object_key, call_id=res.call_id)) is None:
            raise RecognitionResultUnavailableError(res.call_id)

        if stored.call_id != res.call_id or stored.job_id != job_id or stored.source_key != target.object_key:
            raise InferenceCallConflictError(res.call_id, "recognition_result")

        if stored.result.duration_ms != target.duration_ms:
            raise ValueError("Transcript duration mismatch")

        transcripts.append((target.chunk, stored.result))

    transcript = merge_chunk_transcripts(
        transcripts,
        spec=spec,
        duration_ms=prepared.duration_ms,
        offset_ms=offset_ms,
    )
    created = await storage.upload_if_absent(
        transcript.model_dump_json().encode("utf-8"),
        output_key,
        "application/json",
    )

    if not created:
        existing = Transcript.model_validate_json(await read_bytes(storage, output_key, max_bytes=64 * 1024 * 1024))
        if existing != transcript:
            raise ValueError("Conflicting merged transcript")

    return output_key


def _standalone_task(job: ProcessingJob, target: RecognitionTarget, *, require_running: bool = True) -> RecognitionTask:
    if require_running and job.status != ProcessingStatus.RUNNING:
        raise ProcessingNotRunningError(job.id)

    spec = TranscriptionSpec.model_validate(job.spec)
    route = TranscriptionRoute.model_validate(job.execution)

    return build_recognition_task(
        job_id=job.id,
        step=_recognition_step(target),
        chunk_target=target,
        spec=spec,
        route=route,
    )


async def recognize_audio(
    job: ProcessingJob,
    target: RecognitionTarget,
    *,
    recognizer: SpeechRecognizer,
    storage: ObjectStorage,
    scope: InferenceScope,
) -> RecognitionResultRef:
    task = _standalone_task(job, target)
    return await execute_recognition(task, recognizer=recognizer, storage=storage, scope=scope)


async def submit_recognition(
    job: ProcessingJob,
    target: RecognitionTarget,
    *,
    recognizer: AsyncSpeechRecognizer,
    storage: ObjectStorage,
    scope: InferenceScope,
) -> UUID:
    task = _standalone_task(job, target)
    return await execute_recognition_submit(task, recognizer=recognizer, storage=storage, scope=scope)


check_recognition = execute_recognition_check  # Для сохранения внешнего контракта


async def collect_recognition(
    job: ProcessingJob,
    call_id: UUID,
    target: RecognitionTarget,
    *,
    recognizer: AsyncSpeechRecognizer,
    storage: ObjectStorage,
    scope: InferenceScope,
) -> RecognitionResultRef:
    # На этапе collect при уже сохранённом S3 envelope restore может завершиться идемпотентно
    task = _standalone_task(job, target, require_running=False)
    return await execute_recognition_collect(call_id, task, recognizer=recognizer, storage=storage, scope=scope)


async def merge_transcripts(
    job: ProcessingJob,
    prepared: PreparedRecognition,
    results: Sequence[RecognitionResultRef],
    *,
    storage: ObjectStorage,
) -> str:
    spec = TranscriptionSpec.model_validate(job.spec)
    return await assemble_transcript(
        job.id,
        prepared,
        results,
        spec=spec,
        output_key=f"processing/{job.id}/result/transcript.json",
        storage=storage,
    )


__all__ = [
    "assemble_transcript",
    "check_recognition",
    "collect_recognition",
    "execute_recognition",
    "execute_recognition_check",
    "execute_recognition_collect",
    "execute_recognition_submit",
    "merge_transcripts",
    "recognize_audio",
    "submit_recognition",
]
