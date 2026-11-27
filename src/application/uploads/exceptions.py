from http import HTTPStatus

from ddf.application.exceptions import ApplicationError


class FileTooLargeError(ApplicationError):
    status_code = HTTPStatus.CONTENT_TOO_LARGE
    error_code = "file_too_large"

    def __init__(self, *, size: int, limit: int) -> None:
        self.size = size
        self.limit = limit
        super().__init__(f"File size ({size} bytes) exceeds maximum allowed limit ({limit} bytes).")


class InvalidUploadModeError(ApplicationError):
    status_code = HTTPStatus.UNPROCESSABLE_ENTITY
    error_code = "invalid_upload_mode"


class UploadInitializationConflictError(ApplicationError):
    status_code = HTTPStatus.CONFLICT
    error_code = "upload_initialization_conflict"
