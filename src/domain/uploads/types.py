from enum import StrEnum

type CompletionPart = tuple[int, str]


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


__all__ = ["CompletionPart", "UploadMode", "UploadStatus"]
