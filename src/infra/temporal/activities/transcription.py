"""Transcription capability activities (переиспользуются в ``transcribe`` и ``video_analysis``)."""

import time
from uuid import UUID

from ddf.application.utils import get_or_raise_not_found
from temporalio import activity

from src.application.inference import InferenceCall, InferenceResultRef
from src.application.transcription import commands, preparation
from src.application.transcription.dtos import PreparedRecognition, RecognitionResultRef, RecognitionTask
from src.application.transcription.exceptions import TranscriptionProviderUnavailableError
from src.application.transcription.recognizer import AsyncSpeechRecognizer, SpeechRecognizer
from src.infra.observability import media_metrics
from src.infra.temporal.activities.utils import heartbeat_every
from src.infra.temporal.contracts import (
    AssembleTranscriptInput,
    CollectSpeechTaskInput,
    PrepareAudioChunksInput,
    TaskOutcome,
)
from src.infra.temporal.dependencies.inference import inference_repository
from src.infra.temporal.dependencies.transcription import get_transcription_deps, inference_scope, session_factory
from src.infra.temporal.errors import handle_provider_errors
from src.infra.temporal.names import ActivityName

from ._batching import run_capability_batch
from ._progress import safe_report_capability_progress, safe_report_job_progress


def _direct_recognizer(provider: str) -> SpeechRecognizer:
    deps = get_transcription_deps()
    if (recognizer := deps.direct_recognizers.get(provider)) is None:
        raise TranscriptionProviderUnavailableError(provider)
    return recognizer


def _async_recognizer(provider: str) -> AsyncSpeechRecognizer:
    deps = get_transcription_deps()
    if (recognizer := deps.async_recognizers.get(provider)) is None:
        raise TranscriptionProviderUnavailableError(provider)
    return recognizer


@activity.defn(name=ActivityName.PREPARE_AUDIO_CHUNKS)
async def prepare_audio_chunks(request: PrepareAudioChunksInput) -> PreparedRecognition:
    deps = get_transcription_deps()

    await safe_report_job_progress(
        request.job_id,
        reporter=deps.progress,
        session_factory=session_factory,
        phase="preparing",
        force=True,
    )

    async with heartbeat_every():
        started = time.perf_counter()
        prepared = await preparation.prepare_audio_targets(
            request.job_id,
            route=request.route,
            source_key=request.source_key,
            source_version_id=request.source_version_id,
            processor=deps.audio_processor,
            vad=deps.vad,
            storage=deps.storage,
            limits=deps.limits,
            namespace=request.namespace,
        )
        media_metrics.prepare_duration((time.perf_counter() - started) * 1000.0, chunks=len(prepared.targets))
        return prepared


@activity.defn(name=ActivityName.EXECUTE_SPEECH_BATCH)
async def execute_speech_batch(tasks: tuple[RecognitionTask, ...]) -> tuple[TaskOutcome, ...]:
    deps = get_transcription_deps()
    job_id = tasks[0].target.job_id if tasks else None
    total = len(tasks)

    if job_id is not None:
        await safe_report_capability_progress(
            job_id,
            reporter=deps.progress,
            session_factory=session_factory,
            force=True,
            completed=0,
            total=total,
        )

    async def _run_one(task: RecognitionTask) -> InferenceResultRef:
        provider = task.target.model.provider
        recognizer = _direct_recognizer(provider)

        started = time.perf_counter()
        result = await commands.execute_recognition(
            task,
            recognizer=recognizer,
            storage=deps.storage,
            scope=inference_scope,
        )
        media_metrics.recognize_duration((time.perf_counter() - started) * 1000.0, provider=provider, mode="direct")
        return InferenceResultRef(call_id=result.call_id, object_key=result.object_key)

    async def _on_progress(completed: int, batch_total: int) -> None:
        if job_id is None:
            return
        await safe_report_capability_progress(
            job_id,
            reporter=deps.progress,
            session_factory=session_factory,
            force=False,
            completed=completed,
            total=batch_total,
        )

    return await run_capability_batch(
        tasks,
        get_step=lambda t: t.target.step,
        execute_one=_run_one,
        on_progress=_on_progress,
    )


@activity.defn(name=ActivityName.SUBMIT_SPEECH_TASK)
async def submit_speech_task(task: RecognitionTask) -> UUID:
    deps = get_transcription_deps()
    recognizer = _async_recognizer(task.target.model.provider)

    await safe_report_capability_progress(
        task.target.job_id,
        reporter=deps.progress,
        session_factory=session_factory,
        force=True,
    )

    async with heartbeat_every():
        with handle_provider_errors():
            return await commands.execute_recognition_submit(
                task,
                recognizer=recognizer,
                storage=deps.storage,
                scope=inference_scope,
            )


@activity.defn(name=ActivityName.CHECK_SPEECH_TASK)
async def check_speech_task(call_id: UUID) -> bool:
    async with session_factory() as session:
        call = await get_or_raise_not_found(inference_repository(session).get, call_id, InferenceCall)

    recognizer = _async_recognizer(call.provider)

    with handle_provider_errors(read_only=True):
        return await commands.execute_recognition_check(call_id, recognizer=recognizer, scope=inference_scope)


@activity.defn(name=ActivityName.COLLECT_SPEECH_TASK)
async def collect_speech_task(request: CollectSpeechTaskInput) -> RecognitionResultRef:
    deps = get_transcription_deps()
    recognizer = _async_recognizer(request.task.target.model.provider)

    await safe_report_capability_progress(
        request.task.target.job_id,
        reporter=deps.progress,
        session_factory=session_factory,
        force=False,
    )

    async with heartbeat_every():
        with handle_provider_errors(read_only=True):
            return await commands.execute_recognition_collect(
                request.call_id,
                request.task,
                recognizer=recognizer,
                storage=deps.storage,
                scope=inference_scope,
            )


@activity.defn(name=ActivityName.ASSEMBLE_TRANSCRIPT)
async def assemble_transcript_activity(request: AssembleTranscriptInput) -> str:
    deps = get_transcription_deps()

    await safe_report_job_progress(
        request.job_id,
        reporter=deps.progress,
        session_factory=session_factory,
        phase="assembling",
        force=True,
    )

    async with heartbeat_every():
        return await commands.assemble_transcript(
            request.job_id,
            request.prepared,
            request.results,
            spec=request.spec,
            output_key=request.output_key,
            storage=deps.storage,
            offset_ms=request.offset_ms,
        )
