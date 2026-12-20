from typing import Annotated

from dataclasses import dataclass

from pydantic import AfterValidator, BaseModel, BeforeValidator, ConfigDict, Field, PositiveInt, StringConstraints

from src.application.imaging.dtos import ImageSource
from src.application.inference import InferenceTarget, ModelRef
from src.application.processing.dtos import ProcessingResult, ProcessingSpec

from .types import OcrMode


def _normalize_language_code(code: object) -> object:
    return code.strip().lower() if isinstance(code, str) else code


LanguageCode = Annotated[
    str,
    BeforeValidator(_normalize_language_code),
    StringConstraints(min_length=2, max_length=3, pattern=r"^[a-z]{2,3}$"),
]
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


@dataclass(frozen=True, slots=True)
class OcrTask:
    """Внутренняя переиспользуемая задача на OCR операцию."""

    target: InferenceTarget
    source: ImageSource
    languages: tuple[str, ...]

    def __post_init__(self) -> None:
        if self.target.source_key != self.source.ref.key:
            raise ValueError("OCR target source_key does not match ImageSource ref.key")
