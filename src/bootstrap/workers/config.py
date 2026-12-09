from pydantic import Field, PositiveInt
from pydantic_settings import BaseSettings, SettingsConfigDict


class TranscriptionWorkerConfig(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="TRANSCRIPTION_WORKER_")

    max_audio_duration_ms: PositiveInt = Field(
        default=4 * 60 * 60 * 1000,
        description="Максимальная продолжительность аудио в секундах",
    )
    max_audio_chunks: PositiveInt = Field(default=256, description="Максимальное количество чанков")
