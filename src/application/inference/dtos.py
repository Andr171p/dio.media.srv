from dataclasses import dataclass

from pydantic import BaseModel, ConfigDict, Field

from .usage import Usage


class ModelRef(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid", str_strip_whitespace=True)

    provider: str = Field(min_length=1, description="Поставщик моделей", examples=["openai", "aitunnel"])
    id: str = Field(
        min_length=1,
        description="Публичный идентификатор модели",
        examples=["openai/whisper-1", "general:rc"],
    )


@dataclass(frozen=True, slots=True)
class InferenceResponse[T]:
    """Универсальный контракт всех inference-операций."""

    result: T
    usage: Usage | None = None
    model: str | None = None
    provider_request_id: str | None = None
