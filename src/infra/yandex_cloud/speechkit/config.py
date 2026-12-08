from pydantic import Field, PositiveFloat, PositiveInt, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


class SpeechKitConfig(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="SPEECHKIT_")

    api_key: SecretStr
    folder_id: str | None = Field(default=None, description="Идентификатор каталога")

    stt_url: str = "https://stt.api.cloud.yandex.net"
    operations_url: str = "https://operation.api.cloud.yandex.net"

    submit_timeout: PositiveFloat = Field(default=120, description="")
    poll_timeout: PositiveFloat = Field(default=15, description="")
    collect_timeout: PositiveFloat = Field(default=60, description="")

    pool_limit: PositiveInt = Field(default=100)
    limit_per_host: PositiveInt = Field(default=20)

    max_file_bytes: PositiveInt = 32_000_000
