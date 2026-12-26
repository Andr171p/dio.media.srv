from temporalio.client import Client
from temporalio.worker import Worker

from src.infra.temporal.queues import PROCESSING_TASK_QUEUE

from .config import ProcessingWorkerConfig
from .runtime import serve_workers


def create_processing_worker(client: Client, *, config: ProcessingWorkerConfig) -> Worker:
    from src.infra.temporal.activities import processing
    from src.infra.temporal.workflows.frame_extraction import FrameExtractionWorkflow
    from src.infra.temporal.workflows.ocr import OcrWorkflow
    from src.infra.temporal.workflows.transcription import TranscriptionWorkflow
    from src.infra.temporal.workflows.video_analysis import VideoAnalysisWorkflow
    from src.infra.temporal.workflows.vision import VisionWorkflow

    return Worker(
        client,
        task_queue=PROCESSING_TASK_QUEUE,
        workflows=[
            OcrWorkflow,
            VisionWorkflow,
            TranscriptionWorkflow,
            VideoAnalysisWorkflow,
            FrameExtractionWorkflow,
        ],
        activities=[
            processing.start_processing,
            processing.fail_processing,
            processing.request_processing_cancellation,
            processing.confirm_processing_cancellation,
            processing.stage_artifact,
            processing.complete_processing,
            processing.build_ocr_task,
            processing.finalize_ocr,
            processing.build_vision_task_activity,
            processing.finalize_vision,
            processing.build_transcription_plan,
            processing.finalize_transcription,
            processing.assemble_video_results,
        ],
        max_concurrent_activities=config.max_concurrent_activities,
        max_concurrent_workflow_tasks=config.max_concurrent_workflow_tasks,
        graceful_shutdown_timeout=config.graceful_shutdown_timeout,
    )


async def run_processing_worker(client: Client) -> None:
    from src.infra.temporal.dependencies.processing import processing_deps_scope

    config = ProcessingWorkerConfig()

    async with processing_deps_scope():
        await serve_workers(create_processing_worker(client, config=config))


__all__ = ["create_processing_worker", "run_processing_worker"]
