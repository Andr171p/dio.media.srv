from http import HTTPStatus

from ddf.application.exceptions import ApplicationError


class InvalidImageError(ApplicationError):
    status_code = HTTPStatus.BAD_REQUEST
    error_code = "invalid_image"


class UnsupportedImageFormatError(ApplicationError):
    status_code = HTTPStatus.BAD_REQUEST
    error_code = "unsupported_image_format"


class ImageTooLargeError(ApplicationError):
    status_code = HTTPStatus.REQUEST_ENTITY_TOO_LARGE
    error_code = "image_too_large"
