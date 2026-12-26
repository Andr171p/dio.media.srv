from typing import ClassVar

from dataclasses import dataclass
from uuid import UUID

from ddf.domain.events import Event, PublicEvent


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
class ProcessingJobStarted(PublicEvent):
    event_type: ClassVar[str] = "media.processing.job.started"

    job_id: UUID
    asset_id: UUID
    namespace: str
    operation: str


@dataclass(frozen=True, kw_only=True)
class ProcessingJobSucceeded(PublicEvent):
    event_type: ClassVar[str] = "media.processing.job.succeeded"

    job_id: UUID
    asset_id: UUID
    namespace: str
    operation: str


@dataclass(frozen=True, kw_only=True)
class ProcessingJobFailed(PublicEvent):
    event_type: ClassVar[str] = "media.processing.job.failed"

    job_id: UUID
    asset_id: UUID
    namespace: str
    operation: str
    failure_code: str


@dataclass(frozen=True, kw_only=True)
class ProcessingJobCancelled(PublicEvent):
    event_type: ClassVar[str] = "media.processing.job.cancelled"

    job_id: UUID
    asset_id: UUID
    namespace: str
    operation: str


@dataclass(frozen=True, kw_only=True)
class ProcessingJobProgressed(PublicEvent):
    """Best-effort progress: публикуется воркерами, в агрегат и outbox не пишется."""

    event_type: ClassVar[str] = "media.processing.job.progressed"

    job_id: UUID
    asset_id: UUID
    namespace: str
    operation: str
    phase: str
    completed: int | None = None
    total: int | None = None
