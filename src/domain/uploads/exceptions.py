from http import HTTPStatus

from ddf.domain.exceptions import DomainError, InvalidStateError


class InvalidUploadStateError(InvalidStateError):
    error_code = "invalid_upload_state"


class UploadExpiredError(InvalidStateError):
    error_code = "upload_expired"


class UploadNotFoundError(DomainError):
    status_code = HTTPStatus.NOT_FOUND
    error_code = "upload_not_found"


class UploadConflictError(DomainError):
    status_code = HTTPStatus.CONFLICT
    error_code = "upload_conflict"


class UnexpectedUploadPartsError(DomainError):
    status_code = HTTPStatus.BAD_REQUEST
    error_code = "unexpected_upload_parts"


class InvalidUploadPartsError(DomainError):
    status_code = HTTPStatus.UNPROCESSABLE_ENTITY
    error_code = "invalid_upload_parts"


class UploadCompletionConflictError(DomainError):
    status_code = HTTPStatus.CONFLICT
    error_code = "upload_completion_conflict"
