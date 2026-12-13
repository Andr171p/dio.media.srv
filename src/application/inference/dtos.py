from dataclasses import dataclass
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field
from pydantic.alias_generators import to_camel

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


class StoredInferenceResponse[R: BaseModel](BaseModel):
    """Нормализованный checkpoint ответа inference, сохраняется в S3."""

    model_config = ConfigDict(
        alias_generator=to_camel,
        populate_by_name=True,
        frozen=True,
        extra="forbid",
        hide_input_in_errors=True,
    )

    call_id: UUID
    job_id: UUID

    source_key: str

    result: R

    usage: Usage | None = None
    model: str | None = None
    provider_request_id: str | None = None


@dataclass(frozen=True, slots=True)
class InferenceResultRef:
    """Ссылка на сохранённый результат inference."""

    call_id: UUID
    object_key: str


@dataclass(frozen=True, slots=True)
class InferenceTarget:
    """Идентичность конкретной попытки inference."""

    job_id: UUID
    step: str
    model: ModelRef
    source_key: str

    attempt: int = 1

    def __post_init__(self) -> None:
        _require_non_empty("Inference step", self.step)
        _require_non_empty("Inference source key", self.source_key)

        if self.attempt < 1:
            raise ValueError("Inference attempt must be positive")


def _require_non_empty(label: str, value: str) -> None:
    if not value.strip():
        raise ValueError(f"{label} must not be empty")
