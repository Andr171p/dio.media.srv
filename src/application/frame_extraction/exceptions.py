from http import HTTPStatus

from ddf.application.exceptions import ApplicationError


class UnsupportedVideoInputError(ApplicationError):
    status_code = HTTPStatus.BAD_REQUEST
    error_code = "unsupported_video_input"


class ExtractionConflictError(RuntimeError):
    """Existing checkpoint is invalid or does not match the fixed job plan."""


class ExtractionUnavailableError(RuntimeError):
    """The conditional write lost, but its winner cannot be read."""
