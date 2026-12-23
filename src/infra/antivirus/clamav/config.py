from pydantic import Field, PositiveFloat, PositiveInt
from pydantic_settings import BaseSettings, SettingsConfigDict


class ClamAvConfig(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="CLAMAV_")

    host: str = "clamav"
    port: int = 3310

    connect_timeout: PositiveFloat = Field(default=5.0, description="Таймаут подключения")
    scan_timeout: PositiveFloat = Field(default=300.0, description="Таймаут антивирус проверки")

    max_file_size: PositiveInt = 256 * 1024 * 1024

    chunk_size: PositiveInt = 256 * 1024
    response_limit: PositiveInt = 16 * 1024
