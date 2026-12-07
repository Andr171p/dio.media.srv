from typing import ClassVar

from dataclasses import dataclass
from uuid import UUID

from ddf.domain.events import Event

from .calls import InferenceCall, InferenceStatus
from .usage import Usage


@dataclass(frozen=True, slots=True, kw_only=True)
class InferenceUsageUpdated(Event):
    event_type: ClassVar[str] = "inference.usage.updated"

    call_id: UUID
    job_id: UUID

    step: str
    attempt: int

    provider: str
    model: str
    actual_model: str | None

    status: InferenceStatus
    revision: int

    usage: Usage | None


def build_inference_usage_updated_event_from_call(call: InferenceCall) -> InferenceUsageUpdated:
    return InferenceUsageUpdated(
        call_id=call.id,
        job_id=call.job_id,
        step=call.step,
        attempt=call.attempt,
        provider=call.provider,
        model=call.model,
        actual_model=call.actual_model,
        status=call.status,
        revision=call.revision,
        usage=call.usage.model_copy(deep=True) if call.usage is not None else None,
        occurred_on=call.updated_at,
    )


__all__ = ["InferenceUsageUpdated", "build_inference_usage_updated_event_from_call"]
