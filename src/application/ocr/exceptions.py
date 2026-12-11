from http import HTTPStatus

from ddf.application.exceptions import ApplicationError


class UnsupportedOcrInputError(ApplicationError):
    status_code = HTTPStatus.BAD_REQUEST
    error_code = "unsupported_ocr_input"


class UnsupportedOcrLanguageError(ApplicationError):
    status_code = HTTPStatus.BAD_REQUEST
    error_code = "unsupported_ocr_language"
