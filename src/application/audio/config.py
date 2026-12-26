from typing import Self

from pydantic import Field, NonNegativeInt, PositiveInt, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class AudioChunkingConfig(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="AUDIO_CHUNKING_")

    target_duration_ms: PositiveInt = Field(
        default=300_000,
        description="Предпочтительная длительность логического чанка",
    )
    min_duration_ms: PositiveInt = Field(
        default=120_000,
        description="Минимальная желательная длительность чанка",
    )
    max_duration_ms: PositiveInt = Field(
        default=600_000,
        description="Максимальная длительность логического чанка без учёта overlap",
    )
    boundary_search_ms: NonNegativeInt = Field(
        default=15_000,
        description="Радиус поиска безопасной границы разбиения",
    )
    overlap_ms: NonNegativeInt = Field(
        default=10_000,
        description="Дополнительный контекст с каждой стороны чанка",
    )

    @model_validator(mode="after")
    def validate_config(self) -> Self:
        if not self.min_duration_ms <= self.target_duration_ms <= self.max_duration_ms:
            raise ValueError("Expected min_duration_ms <= target_duration_ms <= max_duration_ms")

        if self.overlap_ms >= self.min_duration_ms:
            raise ValueError("Overlap must be smaller than min_duration_ms")

        return self


audio_chunking_config = AudioChunkingConfig()

__all__ = ["AudioChunkingConfig", "audio_chunking_config"]
