from enum import StrEnum


class AssetStatus(StrEnum):
    PENDING = "pending"
    QUARANTINED = "quarantined"
    READY = "ready"
    REJECTED = "rejected"
    FAILED = "failed"
    DELETING = "deleting"
    DELETED = "deleted"
