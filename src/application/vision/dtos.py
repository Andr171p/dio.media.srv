from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field, StringConstraints

from src.application.inference import ModelRef
from src.application.processing.dtos import ProcessingResult, ProcessingSpec

from .types import ImageKind, VisionMode

Prompt = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=4000)]

LanguageCode = Annotated[str, StringConstraints(strip_whitespace=True, to_lower=True, pattern=r"^[a-zA-Z]{2,3}$")]

Description = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=8000)]

Observation = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=1500)]

Limitation = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=1000)]


class VisionSpec(ProcessingSpec):
    mode: VisionMode = Field(default=VisionMode.BALANCED, description="Предпочтительный режим анализа")
    language: LanguageCode = Field(default="ru", description="Язык результата анализа")
    prompt: Prompt | None = Field(
        default=None,
        description="Дополнительная задача визуального анализа. None - стандартное описание изображения.",
    )


class VisionExecution(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    model: ModelRef

    prompt_version: str
    prompt: Prompt

    max_output_tokens: int = Field(ge=128, le=4096)
    max_image_side: int = Field(ge=512, le=4096)


class VisionSummary(ProcessingResult):
    kind: ImageKind
    description: Description


class VisionResult(ProcessingResult):
    kind: ImageKind = Field(description="Основной тип визуального содержимого")
    description: Description = Field(description="Связное описание с учётом поставленной задачи")
    observations: tuple[Observation, ...] = Field(
        max_length=24,
        description="Отдельные наблюдаемые факты и значимые детали",
    )
    limitations: tuple[Limitation, ...] = Field(
        max_length=8,
        description="Что невозможно достоверно определить по изображению",
    )
