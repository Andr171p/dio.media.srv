from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict

from src.application.audio.config import AudioChunkingConfig
from src.application.inference.dtos import ModelRef


class TranscriptionConfig(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="TRANSCRIPTION_", env_nested_delimiter="__")

    fast_model: ModelRef = Field(description="Модель для быстрого распознавания речи")
    accurate_model: ModelRef = Field(description="Модель для качественного распознавания речи")
    chunking: AudioChunkingConfig = Field(
        default_factory=AudioChunkingConfig,
        description="Настройки разбиения длинных аудиозаписей на чанки",
    )
