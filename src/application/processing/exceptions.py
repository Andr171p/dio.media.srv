from http import HTTPStatus
from uuid import UUID

from ddf.application.exceptions import ApplicationError


class ProcessingDisabledError(ApplicationError):
    """Валидный запрос, но на стороне сервиса временно отключен функционал."""

    status_code = HTTPStatus.SERVICE_UNAVAILABLE
    error_code = "processing_disabled"

    def __init__(self, message: str | None = None) -> None:
        msg = message or "Processing is currently disabled."
        super().__init__(msg)


class ProcessingOperationDisabledError(ApplicationError):
    """Запрошена операция, которая не разрешена текущей конфигурацией."""

    status_code = HTTPStatus.BAD_REQUEST
    error_code = "processing_operation_disabled"

    def __init__(self, operation: str, message: str | None = None) -> None:
        self.operation = operation
        msg = message or f"Processing operation '{operation}' is not enabled."
        super().__init__(msg)


class ProcessingSourceUnavailableError(ApplicationError): ...


class ProcessingSourceConflictError(ApplicationError):
    error_code = "processing_source_conflict"
    status_code = HTTPStatus.CONFLICT


class ProcessingArtifactUnavailableError(ApplicationError): ...


class ProcessingSourceTooLargeError(ApplicationError):
    """Размер исходного файла превышает допустимый лимит для обработки."""

    status_code = HTTPStatus.UNPROCESSABLE_ENTITY
    error_code = "processing_source_too_large"

    def __init__(self, size_bytes: int, max_size_bytes: int) -> None:
        self.size_bytes = size_bytes
        self.max_size_bytes = max_size_bytes
        msg = f"Source file size ({size_bytes} bytes) exceeds the maximum allowed limit ({max_size_bytes} bytes)."
        super().__init__(msg)


class UnsupportedProcessingOperationError(ApplicationError):
    status_code = HTTPStatus.BAD_REQUEST
    error_code = "unsupported_processing_operation"


class ProcessingCancellationInProgressError(ApplicationError):
    """"""

    status_code = HTTPStatus.CONFLICT
    error_code = "processing_cancellation_in_progress"

    def __init__(self, job_id: UUID) -> None: ...


class ProcessingNotRunningError(ApplicationError):
    """"""

    status_code = ...
    error_code = "processing_not_running"

    def __init__(self, job_id: UUID) -> None: ...
