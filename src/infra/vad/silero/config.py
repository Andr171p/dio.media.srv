from typing import Self

from pathlib import Path

from pydantic import Field, PositiveInt, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class SileroVadConfig(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="SILERO_VAD_")

    model_path: Path = Field(description="Путь до ONNX-модели Silero VAD")
    ffmpeg_path: str = Field(default="ffmpeg", description="Путь до установленного FFmpeg")

    sample_rate: PositiveInt = Field(default=16_000, description="Частота дискретизации")
    threshold: float = Field(default=0.5, gt=0.0, le=1.0, description="Порог вероятности для начала речи")
    negative_threshold: float | None = Field(
        default=None,
        ge=0.0,
        le=1.0,
        description="Порог окончания речи. По умолчанию threshold - 0.15",
    )
    min_silence_duration_ms: int = Field(
        default=400,
        ge=0,
        description="Минимальная длительность тишины, после которой речь считается завершённой",
    )
    speech_pad_ms: int = Field(default=30, ge=0, description="Отступ вокруг речевого участка")
    process_timeout_s: float | None = Field(
        default=300.0,
        gt=0.0,
        description="Максимальное время декодирования и VAD-обработки одного файла (сек)",
    )

    @model_validator(mode="after")
    def validate_thresholds(self) -> Self:
        if self.negative_threshold is not None and self.negative_threshold >= self.threshold:
            raise ValueError("negative_threshold must be less than threshold")

        return self
