from pydantic import Field, HttpUrl, PositiveFloat, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


class AiTunnelConfig(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="AITUNNEL_")

    api_key: SecretStr
    base_url: HttpUrl = Field(description="OpenAI-совместимый API base URL")
    timeout: PositiveFloat = Field(default=900.0, description="Таймаут запроса")
