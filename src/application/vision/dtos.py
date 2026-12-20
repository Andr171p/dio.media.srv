from typing import Annotated

from dataclasses import dataclass

from pydantic import BaseModel, ConfigDict, Field, StringConstraints

from src.application.imaging.dtos import ImageSource
from src.application.inference import InferenceTarget, ModelRef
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


@dataclass(frozen=True, slots=True)
class VisionTask:
    target: InferenceTarget
    source: ImageSource

    language: str

    prompt_version: str
    prompt: str

    max_output_tokens: int
    max_image_side: int

    def __post_init__(self) -> None:
        if self.target.source_key != self.source.ref.key:
            raise ValueError("Vision target source_key does not match ImageSource ref.key")


def build_vision_task(
    target: InferenceTarget,
    source: ImageSource,
    spec: VisionSpec,
    execution: VisionExecution,
) -> VisionTask:
    if target.model != execution.model:
        raise ValueError("Vision target model does not match fixed VisionExecution")

    return VisionTask(
        target=target,
        source=source,
        language=spec.language,
        prompt_version=execution.prompt_version,
        prompt=execution.prompt,
        max_output_tokens=execution.max_output_tokens,
        max_image_side=execution.max_image_side,
    )
