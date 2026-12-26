from temporalio.client import Client
from temporalio.worker import Worker

from src.infra.temporal.config import VideoWorkerConfig
from src.infra.temporal.queues import VIDEO_TASK_QUEUE

from .runtime import serve_workers


def create_video_worker(client: Client, *, config: VideoWorkerConfig) -> Worker:
    from src.infra.temporal.activities import video

    return Worker(
        client,
        task_queue=VIDEO_TASK_QUEUE,
        activities=[video.prepare_video_plan, video.extract_video_frames],
        max_concurrent_activities=config.max_concurrent_activities,
        graceful_shutdown_timeout=config.graceful_shutdown_timeout,
    )


async def run_video_worker(client: Client) -> None:
    from src.infra.temporal.dependencies.video import video_deps_scope

    config = VideoWorkerConfig()

    async with video_deps_scope(worker_config=config):
        await serve_workers(create_video_worker(client, config=config))


__all__ = ["create_video_worker", "run_video_worker"]
