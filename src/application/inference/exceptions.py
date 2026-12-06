from http import HTTPStatus
from uuid import UUID

from ddf.application.exceptions import ApplicationError


class InvalidInferenceStateError(ApplicationError):
    status_code = HTTPStatus.CONFLICT
    error_code = "invalid_inference_state"

    def __init__(self, call_id: UUID) -> None:
        ...
