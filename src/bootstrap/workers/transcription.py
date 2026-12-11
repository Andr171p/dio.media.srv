from temporalio.client import Client
from temporalio.worker import Worker

from src.application.audio import AudioPreparationLimits
from src.infra.temporal.queues import TRANSCRIPTION_TASK_QUEUE

from .config import TranscriptionWorkerConfig
from .runtime import serve_workers


def create_transcription_worker(client: Client, *, config: TranscriptionWorkerConfig) -> Worker:
    from src.infra.temporal.activities import transcription
    from src.infra.temporal.workflows.transcription import TranscriptionWorkflow

    return Worker(
        client,
        task_queue=TRANSCRIPTION_TASK_QUEUE,
        workflows=[TranscriptionWorkflow],
        activities=[
            transcription.purge_processing_workspace_activity,
            transcription.prepare_recognition_targets,
            transcription.recognize_audio,
            transcription.submit_recognition,
            transcription.check_recognition,
            transcription.collect_recognition,
            transcription.merge_transcripts,
            transcription.stage_transcript,
            transcription.publish_transcript,
        ],
        max_concurrent_activities=config.max_concurrent_activities,
        max_concurrent_workflow_tasks=config.max_concurrent_workflow_tasks,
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
