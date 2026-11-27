from typing import ClassVar

from dataclasses import dataclass
from uuid import UUID

from ddf.domain.events import Event


@dataclass(frozen=True, kw_only=True)
class AssetReady(Event):
    event_type: ClassVar[str] = "media.asset.ready"

    asset_id: UUID


@dataclass(frozen=True, kw_only=True)
class AssetDeletionRequested(Event):
    event_type: ClassVar[str] = "asset.deletion_requested"

    asset_id: UUID


@dataclass(frozen=True, kw_only=True)
class AssetDeleted(Event):
    event_type: ClassVar[str] = "asset.deleted"

    asset_id: UUID


@dataclass(frozen=True, kw_only=True)
class AssetRejected(Event):
    event_type: ClassVar[str] = "asset.rejected"

    asset_id: UUID
