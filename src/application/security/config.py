from datetime import timedelta

from pydantic import Field, PositiveInt
from pydantic_settings import BaseSettings, SettingsConfigDict


class SecurityPolicyConfig(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="SECURITY_POLICY_")

    version: str = "v1"
    allowed_scanners: frozenset[str] = Field(default=frozenset({"clamav"}), min_length=1)

    max_file_size: PositiveInt = Field(default=256 * 1024 * 1024)

    max_signature_age: timedelta = Field(timedelta(hours=48), gt=timedelta())
    max_report_age: timedelta = Field(default=timedelta(minutes=30), gt=timedelta())

    require_sha256: bool = True
