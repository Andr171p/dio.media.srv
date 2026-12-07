from typing import Annotated

from collections.abc import Mapping
from decimal import Decimal
from enum import StrEnum

from pydantic import BaseModel, ConfigDict, Field
from pydantic.alias_generators import to_camel

from .exceptions import InferenceUsageConflictError

Quantity = Annotated[Decimal, Field(ge=0, allow_inf_nan=False)]


class UsageMetric(StrEnum):
    INPUT_TOKENS = "input_tokens"
    OUTPUT_TOKENS = "output_tokens"
    TOTAL_TOKENS = "total_tokens"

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

    model_config = ConfigDict(frozen=True, extra="forbid")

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


def merge_usage(current: Usage | None, incoming: Usage | None) -> Usage | None:
    if incoming is None:
        return current

    if current is None:
        return incoming.model_copy(deep=True)

    metrics = dict(current.metrics)

    for metric, quantity in incoming.metrics.items():
        if metric in metrics and metrics[metric] != quantity:
            raise InferenceUsageConflictError(metric)

        metrics[metric] = quantity

    if (
        current.reported_charge is not None
        and incoming.reported_charge is not None
        and current.reported_charge != incoming.reported_charge
    ):
        raise InferenceUsageConflictError("reported_charge")

    return Usage(
        metrics=metrics,
        reported_charge=(incoming.reported_charge or current.reported_charge),
    )
