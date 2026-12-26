from typing import ClassVar

from dataclasses import dataclass
from uuid import UUID

from ddf.domain.events import Event, PublicEvent


@dataclass(frozen=True, kw_only=True)
class AssetReady(PublicEvent):
    event_type: ClassVar[str] = "media.asset.ready"

    asset_id: UUID
    namespace: str
    origin: str


@dataclass(frozen=True, kw_only=True)
class AssetDeletionRequested(Event):
    event_type: ClassVar[str] = "asset.deletion_requested"

    asset_id: UUID


@dataclass(frozen=True, kw_only=True)
class AssetDeleted(PublicEvent):
    event_type: ClassVar[str] = "media.asset.deleted"

    asset_id: UUID
    namespace: str
    origin: str


@dataclass(frozen=True, kw_only=True)
class AssetRejected(PublicEvent):
    event_type: ClassVar[str] = "media.asset.rejected"

    asset_id: UUID
    namespace: str
    origin: str
