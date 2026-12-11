from enum import StrEnum


class AssetOrigin(StrEnum):
    UPLOADED = "uploaded"
    GENERATED = "generated"


class AssetStatus(StrEnum):
    PENDING = "pending"
    QUARANTINED = "quarantined"
    READY = "ready"
    REJECTED = "rejected"
    FAILED = "failed"
    DELETING = "deleting"
    DELETED = "deleted"


class AssetFailureReason(StrEnum):
    MALWARE_DETECTED = "malware_detected"
    CONTENT_NOT_SCANNABLE = "content_not_scannable"
    UNSUPPORTED_CONTENT_TYPE = "unsupported_content_type"
    SIZE_MISMATCH = "size_mismatch"
    INVALID_CONTENT = "invalid_content"
    PROCESSING_FAILED = "processing_failed"
