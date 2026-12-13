from http import HTTPStatus

from ddf.application.exceptions import ApplicationError


class UnsupportedVisionConfigurationError(ApplicationError):
    status_code = HTTPStatus.UNPROCESSABLE_ENTITY
    error_code = "unsupported_vision_configuration"


class UnsupportedVisionInputError(ApplicationError):
    status_code = HTTPStatus.BAD_REQUEST
    error_code = "unsupported_vision_input"
