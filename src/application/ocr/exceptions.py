from http import HTTPStatus

from ddf.application.exceptions import ApplicationError


class UnsupportedOcrInputError(ApplicationError):
    status_code = HTTPStatus.BAD_REQUEST
    error_code = "unsupported_ocr_input"


class UnsupportedOcrLanguageError(ApplicationError):
    status_code = HTTPStatus.BAD_REQUEST
    error_code = "unsupported_ocr_language"


class UnsupportedOcrConfigurationError(ApplicationError):
    status_code = HTTPStatus.BAD_REQUEST
    error_code = "unsupported_ocr_configuration"


class OcrInferenceRecoveryRequiredError(ApplicationError):
    status_code = HTTPStatus.CONFLICT
    error_code = "ocr_inference_recovery_required"
