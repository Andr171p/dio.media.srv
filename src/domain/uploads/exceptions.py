from ddf.domain.exceptions import InvalidStateError


class UploadExpiredError(InvalidStateError):
    error_code = "upload_expired"
