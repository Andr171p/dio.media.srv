from pydantic import Field, HttpUrl, PositiveFloat, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict

AITUNNEL_PROVIDER = "aitunnel"


class AiTunnelConfig(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="AITUNNEL_")

    api_key: SecretStr
    base_url: HttpUrl = Field(default="https://api.aitunnel.ru/v1", description="OpenAI-совместимый API base URL")  # type: ignore[assignment]
    timeout: PositiveFloat = Field(default=900.0, description="Таймаут запроса")
