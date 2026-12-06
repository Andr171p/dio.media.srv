from typing import Annotated

from collections.abc import Mapping
from decimal import Decimal
from enum import StrEnum

from pydantic import BaseModel, ConfigDict, Field
from pydantic.alias_generators import to_camel

Quantity = Annotated[Decimal, Field(ge=0, allow_inf_nan=False)]


class UsageMetric(StrEnum):
    INPUT_TOKENS = "input_tokens"
    OUTPUT_TOKENS = "output_tokens"

    CACHED_INPUT_TOKENS = "cached_input_tokens"
    REASONING_TOKENS = "reasoning_tokens"

    AUDIO_SECONDS = "audio_seconds"
    BILLABLE_AUDIO_SECONDS = "billable_audio_seconds"

    VIDEO_SECONDS = "video_seconds"

    INPUT_IMAGES = "input_images"
    OUTPUT_IMAGES = "output_images"

    DOCUMENT_PAGES = "document_pages"

    CPU_SECONDS = "cpu_seconds"
    GPU_SECONDS = "gpu_seconds"


class ReportedCharge(BaseModel):
    """Фактическая стоимость рассчитанная провайдером."""
    amount: Quantity = Field(description="Начисление, прямо указанное провайдером")
    currency: str = Field(pattern=r"^[A-Z]{3}$", description="ISO 4217 код валюты")


class Usage(BaseModel):
    """Нормализованные сведения о потреблении одного вызова."""

    model_config = ConfigDict(alias_generator=to_camel, populate_by_name=True, frozen=True)

    metrics: Mapping[str, Quantity] = Field(
        default_factory=dict,
        description="Нормализованное потребление ресурсов",
    )
    reported_charge: ReportedCharge | None = Field(
        default=None,
        description="Стоимость рассчитанная провайдером",
    )
