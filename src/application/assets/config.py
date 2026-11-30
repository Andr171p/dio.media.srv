from typing import Annotated

from datetime import timedelta

from pydantic import BeforeValidator, Field
from pydantic_settings import BaseSettings, SettingsConfigDict

DEFAULT_INLINE_CONTENT_TYPES: frozenset[str] = frozenset(
    {
        "image/jpeg",
        "image/png",
        "image/webp",
        "image/gif",
        "audio/ogg",
        "audio/mpeg",
        "audio/wav",
        "audio/mp4",
        "video/mp4",
        "video/webm",
    }
)


def _parse_content_types(value: object) -> object:
    if isinstance(value, str):
        stripped = value.strip()
        if not stripped:
            return frozenset()
        if not stripped.startswith("["):
            return frozenset(item.strip().lower() for item in stripped.split(",") if item.strip())
    return value


InlineContentTypes = Annotated[frozenset[str], BeforeValidator(_parse_content_types)]


class DownloadConfig(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="DOWNLOAD_")

    grant_ttl: timedelta = Field(default=timedelta(minutes=15), description="TTL для скачивания файла")
    inline_content_types: InlineContentTypes = Field(
        default=DEFAULT_INLINE_CONTENT_TYPES,
        description="MIME-типы, допустимые для inline-отдачи",
    )
