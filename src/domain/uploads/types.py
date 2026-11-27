from enum import StrEnum


class UploadMode(StrEnum):
    SINGLE = "single"
    MULTIPART = "multipart"


class UploadStatus(StrEnum):
    INITIALIZING = "initializing"
    OPEN = "open"
    FINALIZING = "finalizing"
    COMPLETED = "completed"
    ABORTED = "aborted"
    EXPIRED = "expired"
    FAILED = "failed"
