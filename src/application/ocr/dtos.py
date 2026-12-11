from typing import Annotated

from pydantic import AfterValidator, BaseModel, Field, PositiveInt, StringConstraints

from src.application.processing.dtos import ProcessingResult, ProcessingSpec

LanguageCode = Annotated[str, StringConstraints(strip_whitespace=True, to_lower=True, pattern=r"^[a-z]{2,3}$")]
LanguageCodes = Annotated[tuple[LanguageCode, ...], AfterValidator(lambda languages: tuple(sorted(set(languages))))]

UnitFloat = Annotated[float, Field(ge=0, le=1)]


class OcrSpec(ProcessingSpec):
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
