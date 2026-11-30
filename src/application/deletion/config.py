from datetime import timedelta

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class DeletionConfig(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="DELETION_")

    cleanup_grace_period: timedelta = Field(default=timedelta(minutes=10))
