from datetime import timedelta

from pydantic import Field, PositiveInt
from pydantic_settings import BaseSettings, SettingsConfigDict


class TranscriptionWorkerConfig(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="TRANSCRIPTION_WORKER_")

    max_audio_duration_ms: PositiveInt = Field(
        default=4 * 60 * 60 * 1000,
        description="Максимальная продолжительность аудио (мс)",
    )
    max_audio_chunks: PositiveInt = Field(default=256, description="Максимальное количество чанков")
    max_concurrent_activities: PositiveInt = Field(
        default=16,
        description="Параллельные Temporal activities на одном transcription worker",
    )
    max_concurrent_workflow_tasks: PositiveInt = Field(
        default=16,
        description="Параллельные workflow tasks на одном transcription worker",
    )
    graceful_shutdown_timeout: timedelta = Field(
        default=timedelta(seconds=60),
        description="Таймаут graceful shutdown worker",
    )


class ProcessingWorkerConfig(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="PROCESSING_WORKER_")

    max_concurrent_activities: PositiveInt = Field(
        default=32,
        description="Параллельные Temporal activities на одном processing worker",
    )
    graceful_shutdown_timeout: timedelta = Field(
        default=timedelta(seconds=30),
        description="Таймаут graceful shutdown worker",
    )


__all__ = ["ProcessingWorkerConfig", "TranscriptionWorkerConfig"]
