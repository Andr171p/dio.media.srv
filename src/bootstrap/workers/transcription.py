from temporalio.client import Client
from temporalio.worker import Worker

from src.application.audio import AudioPreparationLimits
from src.infra.temporal.queues import TRANSCRIPTION_TASK_QUEUE

from .config import TranscriptionWorkerConfig
from .runtime import serve_workers


def create_transcription_worker(client: Client, *, config: TranscriptionWorkerConfig) -> Worker:
    from src.infra.temporal.activities import transcription

    return Worker(
        client,
        task_queue=TRANSCRIPTION_TASK_QUEUE,
        activities=[
            transcription.prepare_audio_chunks,
            transcription.execute_speech_batch,
            transcription.submit_speech_task,
            transcription.check_speech_task,
            transcription.collect_speech_task,
            transcription.assemble_transcript_activity,
        ],
        max_concurrent_activities=config.max_concurrent_activities,
        graceful_shutdown_timeout=config.graceful_shutdown_timeout,
    )


async def run_transcription_worker(client: Client) -> None:
    from src.infra.temporal.dependencies.transcription import transcription_deps_scope

    config = TranscriptionWorkerConfig()
    limits = AudioPreparationLimits(
        max_duration_ms=config.max_audio_duration_ms,
        max_chunks=config.max_audio_chunks,
    )

    async with transcription_deps_scope(limits=limits):
        await serve_workers(create_transcription_worker(client, config=config))


__all__ = ["create_transcription_worker", "run_transcription_worker"]
