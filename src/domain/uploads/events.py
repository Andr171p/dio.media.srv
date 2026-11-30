from typing import ClassVar

from dataclasses import dataclass
from uuid import UUID

from ddf.domain.events import Event


@dataclass(frozen=True, kw_only=True)
class UploadInitializationRequested(Event):
    event_type: ClassVar[str] = "upload.initialization_requested"

    upload_id: UUID


@dataclass(frozen=True, kw_only=True)
class UploadCompletionRequested(Event):
    event_type: ClassVar[str] = "upload.completion_requested"

    upload_id: UUID


@dataclass(frozen=True, kw_only=True)
class UploadExpired(Event):
    event_type: ClassVar[str] = "upload.expired"

    upload_id: UUID
    asset_id: UUID
