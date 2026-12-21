from datetime import timedelta

from pydantic import Field, PositiveInt
from pydantic_settings import BaseSettings, SettingsConfigDict

from src.infra.temporal.config import OcrWorkerConfig, TranscriptionWorkerConfig, VideoWorkerConfig, VisionWorkerConfig


class ProcessingWorkerConfig(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="PROCESSING_WORKER_")

    max_concurrent_activities: PositiveInt = Field(
        default=32,
        description="Параллельные Temporal activities на одном processing worker",
    )
    max_concurrent_workflow_tasks: PositiveInt = Field(
        default=32,
        description="Параллельные workflow tasks на одном processing worker",
    )
    graceful_shutdown_timeout: timedelta = Field(
        default=timedelta(seconds=30),
        description="Таймаут graceful shutdown worker",
    )


__all__ = [
    "OcrWorkerConfig",
    "ProcessingWorkerConfig",
    "TranscriptionWorkerConfig",
    "VideoWorkerConfig",
    "VisionWorkerConfig",
]
