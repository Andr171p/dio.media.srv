from datetime import timedelta

from pydantic import Field, PositiveInt
from pydantic_settings import BaseSettings, SettingsConfigDict


class TemporalConfig(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="TEMPORAL_")

    address: str = Field(default="localhost:7233", description="Адрес Temporal frontend")
    namespace: str = Field(default="default")
    max_concurrent_activities: PositiveInt = Field(
        default=16,
        description="Максимальное число параллельно запускаемых activities",
    )
    graceful_shutdown_timeout: timedelta = Field(default=timedelta(seconds=30))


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
    recognition_concurrency: PositiveInt = Field(
        default=8,
        description="Сколько chunk-recognitions параллельно внутри одного TranscriptionWorkflow",
    )
    graceful_shutdown_timeout: timedelta = Field(
        default=timedelta(seconds=60),
        description="Таймаут graceful shutdown worker",
    )


class OcrWorkerConfig(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="OCR_WORKER_")

    max_concurrent_activities: PositiveInt = Field(
        default=8,
        description="Параллельные Temporal activities на одном OCR worker",
    )
    max_concurrent_workflow_tasks: PositiveInt = Field(
        default=16,
        description="Параллельные workflow tasks на одном OCR worker",
    )
    graceful_shutdown_timeout: timedelta = Field(
        default=timedelta(seconds=60),
        description="Таймаут graceful shutdown worker",
    )


class VisionWorkerConfig(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="VISION_WORKER_")

    max_concurrent_activities: PositiveInt = Field(
        default=8,
        description="Параллельные Temporal activities на одном vision worker",
    )
    max_concurrent_workflow_tasks: PositiveInt = Field(
        default=16,
        description="Параллельные workflow tasks на одном vision worker",
    )
    graceful_shutdown_timeout: timedelta = Field(
        default=timedelta(seconds=60),
        description="Таймаут graceful shutdown worker",
    )


class VideoWorkerConfig(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="VIDEO_WORKER_")

    max_concurrent_activities: PositiveInt = Field(
        default=2,
        description="Параллельные Temporal activities подготовки видео на одном worker",
    )
    max_concurrent_preparations: PositiveInt = Field(
        default=2,
        description="Максимум одновременных декодирований PyAV в процессе",
    )
    graceful_shutdown_timeout: timedelta = Field(
        default=timedelta(seconds=90),
        description="Таймаут graceful shutdown video worker",
    )
