from pydantic import Field, PositiveInt
from pydantic_settings import BaseSettings, SettingsConfigDict


class ProcessingConfig(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="PROCESSING_")

    enabled: bool = Field(
        default=True,
        description="Whether new processing jobs are accepted",
    )
    enabled_operations: frozenset[str] = Field(
        default_factory=frozenset,
        description="Processing operations enabled in this deployment",
    )
    max_source_size_bytes: PositiveInt | None = Field(
        default=None,
        description="Maximum source asset size allowed for processing",
    )
