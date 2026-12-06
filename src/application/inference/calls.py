from dataclasses import dataclass, replace
from datetime import datetime
from enum import StrEnum
from uuid import UUID

from .dtos import InferenceResponse
from .exceptions import InvalidInferenceStateError
from .usage import Usage


class InferenceStatus(StrEnum):
    RUNNING = "running"
    SUCCEEDED = "succeeded"
    FAILED = "failed"
    UNKNOWN = "unknown"


@dataclass(frozen=True, slots=True, kw_only=True)
class InferenceCall:
    """Одна логическая попытка выполнения inference локальной или облачной модели."""

    id: UUID
    created_at: datetime
    updated_at: datetime

    job_id: UUID
    step: str
    attempt: int = 1

    provider: str
    model: str
    actual_model: str | None = None

    status: InferenceStatus

    provider_request_id: str | None = None
    result_key: str | None = None

    usage: Usage | None = None
    finished_at: datetime | None = None

    revision: int = 1


def complete_inference_call(
    call: InferenceCall,
    response: InferenceResponse,
    *,
    now: datetime,
) -> InferenceCall:
    if call.status != InferenceStatus.RUNNING:
        raise InvalidInferenceStateError(call.id)

    return replace(
        call,
        status=InferenceStatus.SUCCEEDED,
        actual_model=response.model,
        provider_request_id=response.provider_request_id,
        usage=response.usage,
        updated_at=now,
        finished_at=now,
        revision=call.revision + 1,
    )
