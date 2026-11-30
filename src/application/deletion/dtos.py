from dataclasses import dataclass
from datetime import datetime
from uuid import UUID


@dataclass(frozen=True, slots=True)
class DeletionPlan:
    asset_id: UUID

    cleanup_not_before: datetime
    storage_keys: tuple[str, ...] = ()

    already_deleted: bool = False
