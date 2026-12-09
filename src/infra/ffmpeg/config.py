from pydantic import Field, PositiveFloat, PositiveInt
from pydantic_settings import BaseSettings, SettingsConfigDict


class FFmpegConfig(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="FFMPEG_")

    path: str = Field(default="ffmpeg", description="Путь до установленного ffmpeg")
    threads: PositiveInt = Field(default=1, description="Количество используемых потоков для обработки")


class FFprobeConfig(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="FFPROBE_")

    path: str = Field(default="ffprobe", description="Путь до установленного ffprobe")


class MediaToolsConfig(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="MEDIA_TOOLS_", env_nested_delimiter="__", extra="ignore")

    ffmpeg: FFmpegConfig = Field(default_factory=FFmpegConfig)
    ffprobe: FFprobeConfig = Field(default_factory=FFprobeConfig)
    command_timeout: PositiveFloat = Field(default=600.0, description="Таймаут выполнения команды в секундах")
