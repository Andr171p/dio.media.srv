from http import HTTPStatus

from ddf.application.exceptions import ApplicationError


class UnsupportedTranscriptionConfigurationError(ApplicationError):
    status_code = HTTPStatus.BAD_REQUEST
    error_code = "unsupported_transcription_configuration"


class TranscriptionProviderUnavailableError(ApplicationError):
    status_code = HTTPStatus.SERVICE_UNAVAILABLE
    error_code = "transcription_provider_unavailable"


class RecognitionFailedError(ApplicationError):
    status_code = ...
    error_code = ...


class RecognitionResultUnavailableError(ApplicationError):
    status_code = ...
    error_code = ...
