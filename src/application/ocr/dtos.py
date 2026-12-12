from typing import Annotated

from dataclasses import dataclass
from uuid import UUID

from pydantic import AfterValidator, BaseModel, ConfigDict, Field, PositiveInt, StringConstraints

from src.application.inference import ModelRef, Usage
from src.application.processing.dtos import ProcessingResult, ProcessingSpec

from .types import OcrMode

LanguageCode = Annotated[str, StringConstraints(strip_whitespace=True, to_lower=True, pattern=r"^[a-z]{2,3}$")]
LanguageCodes = Annotated[tuple[LanguageCode, ...], AfterValidator(lambda languages: tuple(sorted(set(languages))))]

UnitFloat = Annotated[float, Field(ge=0, le=1)]


class OcrSpec(ProcessingSpec):
    mode: OcrMode = OcrMode.FAST
    languages: LanguageCodes = Field(default=("en", "ru"), min_length=1, max_length=8)


class Point(BaseModel):
    x: UnitFloat
    y: UnitFloat


class OcrLine(BaseModel):
    text: str = Field(min_length=1, description="Полное текстовое представление")
    polygon: tuple[Point, ...] = Field(min_length=3, description="Нормализованные координаты в диапазоне 0–1")
    confidence: UnitFloat | None = Field(default=None, description="Оценка уверенности движка, если доступна")


class OcrResult(ProcessingResult):
    """Если адаптер OCR самостоятельно изменяет размеры изображения,
    добавляет padding или поворачивает его, он должен преобразовать координаты обратно.
    """

    text: str

    width: PositiveInt
    height: PositiveInt

    lines: tuple[OcrLine, ...] = Field(default=(), description="Строки в предполагаемом порядке чтения")


class OcrExecution(BaseModel):
    """Данные с которыми вызывалась OCR operation."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    model: ModelRef


class OcrRecoveryEnvelope(BaseModel):
    """Нормализованный JSON для хранения результата OCR в S3."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    job_id: UUID
    call_id: UUID

    source_key: str

    result: OcrResult

    usage: Usage | None = None
    model: str | None = None
    provider_request_id: str | None = None


@dataclass(frozen=True, slots=True)
class RecognitionTarget:
    source_key: str
    source_version_id: str | None = None
