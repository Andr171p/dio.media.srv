"""python -m src.infra.temporal.worker processing"""

from typing import TYPE_CHECKING

from datetime import timedelta

from temporalio.client import Client
from temporalio.worker import Worker

from src.infra.temporal.queues import TRANSCRIPTION_TASK_QUEUE

from .config import TranscriptionWorkerConfig
from .runtime import serve_worker

if TYPE_CHECKING:
    from src.application.audio import AudioPreparationLimits


async def run_transcription_worker(client: Client) -> None:
    from src.infra.temporal.activities import transcription
    from src.infra.temporal.dependencies.transcription import transcription_deps_scope
    from src.infra.temporal.workflows.transcription import TranscriptionWorkflow

    config = TranscriptionWorkerConfig()
    limits = AudioPreparationLimits(
        max_duration_ms=config.max_audio_duration_ms,
        max_chunks=config.max_audio_chunks,
    )

    async with transcription_deps_scope(limits=limits):
        worker = Worker(
            client,
            task_queue=TRANSCRIPTION_TASK_QUEUE,
            workflows=[TranscriptionWorkflow],
            activities=[
                transcription.prepare_recognition_targets,
                transcription.recognize_audio,
                transcription.submit_recognition,
                transcription.check_recognition,
                transcription.collect_recognition,
                transcription.merge_transcripts,
                transcription.stage_transcript,
                transcription.publish_transcript,
            ],
            max_concurrent_activities=16,
            max_concurrent_workflow_tasks=16,
            graceful_shutdown_timeout=timedelta(seconds=60),
        )
        await serve_worker(worker)
