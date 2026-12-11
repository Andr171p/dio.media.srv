from typing import ClassVar

from dataclasses import dataclass
from uuid import UUID

from ddf.domain.events import Event


@dataclass(frozen=True, kw_only=True)
class ProcessingJobCreated(Event):
    event_type: ClassVar[str] = "media.processing.job.created"

    job_id: UUID
    operation: str


@dataclass(frozen=True, kw_only=True)
class ProcessingJobCancellationRequested(Event):
    event_type: ClassVar[str] = "media.processing.job.cancellation_requested"

    job_id: UUID


@dataclass(frozen=True, kw_only=True)
class ProcessingJobSucceeded(Event):
    event_type: ClassVar[str] = "media.processing.job.succeeded"

    job_id: UUID


@dataclass(frozen=True, kw_only=True)
class ProcessingJobFailed(Event):
    event_type: ClassVar[str] = "media.processing.job.failed"

    job_id: UUID


@dataclass(frozen=True, kw_only=True)
class ProcessingJobCancelled(Event):
    event_type: ClassVar[str] = "media.processing.job.cancelled"

    job_id: UUID
