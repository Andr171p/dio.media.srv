"""Переиспользуемые методы для выполнения операций с одним медиа объектом."""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path
from uuid import UUID

from ddf.application.storage import ObjectStorage, local_object

from src.application.inference import (
    InferenceCall,
    InferenceResponse,
    InferenceScope,
    InferenceStatus,
    InferenceTarget,
    tracking,
)
from src.application.inference.execution import execute_direct_inference
from src.application.inference.provider_errors import ProviderError
from src.application.inference.recovery import InferenceEnvelopeStore
from src.application.processing.exceptions import ProcessingNotRunningError
from src.domain.processing import ProcessingJob, ProcessingStatus

from .dtos import RecognitionResultRef, RecognitionTarget, StoredRecognitionResponse, Transcript, TranscriptionSpec
from .recognizer import AsyncSpeechRecognizer, SpeechRecognizer
from .routing import TranscriptionRoute, build_recognition_spec


def _validate_target(
    job: ProcessingJob,
    target: RecognitionTarget,
    invocation: InferenceTarget,
    route: TranscriptionRoute,
) -> None:
    if (invocation.job_id, invocation.source_key, invocation.model) != (job.id, target.object_key, route.model):
        raise ValueError("ASR inference target mismatch")


async def recognize_audio_target(
    job: ProcessingJob,
    target: RecognitionTarget,
    invocation: InferenceTarget,
    *,
    spec: TranscriptionSpec,
    route: TranscriptionRoute,
    recognizer: SpeechRecognizer,
    storage: ObjectStorage,
    scope: InferenceScope,
    max_source_bytes: int | None = None,
) -> RecognitionResultRef:
    _validate_target(job, target, invocation, route)

    spec = build_recognition_spec(spec, route)
    envelope_store = InferenceEnvelopeStore[Transcript](storage, envelope_type=StoredRecognitionResponse)

    @asynccontextmanager
    async def prepare() -> AsyncIterator[Path]:
        if job.status != ProcessingStatus.RUNNING:
            raise ProcessingNotRunningError(job.id)

        recognizer.validate(spec, model=route.model.id)

        async with local_object(storage, target.object_key, max_bytes=max_source_bytes) as audio:
            yield audio

    async def invoke(audio: Path) -> InferenceResponse[Transcript]:
        return await recognizer.recognize(audio, spec, model=route.model.id, duration_ms=target.duration_ms)

    ref = await execute_direct_inference(
        invocation,
        prepare=prepare,
        invoke=invoke,
        envelope_store=envelope_store,
        scope=scope,
    )
    return RecognitionResultRef(chunk_index=target.chunk.index, call_id=ref.call_id, object_key=ref.object_key)


async def submit_recognition_target(
    job: ProcessingJob,
    target: RecognitionTarget,
    invocation: InferenceTarget,
    *,
    spec: TranscriptionSpec,
    route: TranscriptionRoute,
    recognizer: AsyncSpeechRecognizer,
    storage: ObjectStorage,
    scope: InferenceScope,
    max_source_bytes: int | None = None,
) -> UUID:
    _validate_target(job, target, invocation, route)
    spec = build_recognition_spec(spec, route)

    if (call := await tracking.find_call(invocation, scope=scope)) is not None:
        tracking.validate_call(call, invocation)
        tracking.require_request_id(call)
        return call.id

    if job.status != ProcessingStatus.RUNNING:
        raise ProcessingNotRunningError(job.id)

    recognizer.validate(spec, model=route.model.id)

    async with local_object(storage, target.object_key, max_bytes=max_source_bytes) as audio:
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


async def check_recognition_target(
    call_id: UUID,
    invocation: InferenceTarget,
    *,
    recognizer: AsyncSpeechRecognizer,
    scope: InferenceScope,
) -> bool:
    call = await tracking.get_call(call_id, scope=scope)
    tracking.validate_call(call, invocation)
    return await check_recognition_call(call, recognizer=recognizer, scope=scope)


async def check_recognition_call(
    call: InferenceCall,
    *,
    recognizer: AsyncSpeechRecognizer,
    scope: InferenceScope,
) -> bool:
    if call.status == InferenceStatus.SUCCEEDED:
        return True

    request_id = tracking.require_request_id(call)

    try:
        return await recognizer.is_ready(request_id)
    except ProviderError as error:
        await tracking.handle_operation_error(call, error, scope=scope)
        raise


async def collect_recognition_target(
    job: ProcessingJob,
    call_id: UUID,
    target: RecognitionTarget,
    invocation: InferenceTarget,
    *,
    spec: TranscriptionSpec,
    route: TranscriptionRoute,
    recognizer: AsyncSpeechRecognizer,
    storage: ObjectStorage,
    scope: InferenceScope,
) -> RecognitionResultRef:
    _validate_target(job, target, invocation, route)
    call = await tracking.get_call(call_id, scope=scope)
    envelope_store = InferenceEnvelopeStore[Transcript](storage, envelope_type=StoredRecognitionResponse)

    if (restored := await envelope_store.restore(call, invocation, scope=scope)) is None:
        request_id = tracking.require_request_id(call)

        if job.status != ProcessingStatus.RUNNING:
            raise ProcessingNotRunningError(job.id)

        spec = build_recognition_spec(spec, route)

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


__all__ = [
    "check_recognition_target",
    "collect_recognition_target",
    "recognize_audio_target",
    "submit_recognition_target",
]
