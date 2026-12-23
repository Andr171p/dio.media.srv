from pydantic import Field, PositiveFloat, PositiveInt
from pydantic_settings import BaseSettings, SettingsConfigDict


class FFmpegConfig(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="FFMPEG_")

    path: str = Field(default="ffmpeg", description="Путь до установленного ffmpeg")
    threads: PositiveInt = Field(default=1, description="Количество используемых потоков для обработки")


class FFprobeLimits(BaseSettings):
    timeout_seconds: float = Field(default=30, gt=0, allow_inf_nan=False)

    max_source_bytes: PositiveInt = 8 * 1024**3
    max_output_bytes: PositiveInt = 256 * 1024
    max_streams: PositiveInt = 32
    max_duration_ms: PositiveInt = 8 * 60 * 60 * 1000

    probe_bytes: PositiveInt = 8 * 1024**2
    analyze_us: PositiveInt = 5_000_000

    max_allocation_bytes: PositiveInt = 128 * 1024**2


class FFprobeConfig(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="FFPROBE_")

    path: str = Field(default="ffprobe", description="Путь до установленного ffprobe")
    limits: FFprobeLimits = Field(default_factory=FFprobeLimits, description="Лимиты и ограничения")


class MediaToolsConfig(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="MEDIA_TOOLS_", env_nested_delimiter="__", extra="ignore")

    ffmpeg: FFmpegConfig = Field(default_factory=FFmpegConfig)
    ffprobe: FFprobeConfig = Field(default_factory=FFprobeConfig)
    command_timeout: PositiveFloat = Field(default=600.0, description="Таймаут выполнения команды в секундах")
