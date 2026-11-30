from http import HTTPStatus
from uuid import UUID

from ddf.application.exceptions import ApplicationError


class UploadAcceptanceConflictError(ApplicationError):
    status_code = HTTPStatus.CONFLICT
    error_code = "upload_acceptance_conflict"


class UploadPartMismatchError(ApplicationError):
    """ETag части в запросе завершения не совпадает с фактическим ETag в хранилище."""

    status_code = HTTPStatus.UNPROCESSABLE_ENTITY
    error_code = "upload_part_mismatch"

    def __init__(self, part_number: int, *, expected_etag: str, actual_etag: str) -> None:
        self.part_number = part_number
        self.expected_etag = expected_etag
        self.actual_etag = actual_etag
        message = (
            f"Multipart upload part {part_number} ETag mismatch: "
            f"expected {expected_etag!r}, got {actual_etag!r}."
        )
        super().__init__(message)


class UploadSizeMismatchError(ApplicationError):
    """Фактический размер загруженного файла не совпадает с заявленным."""

    status_code = HTTPStatus.UNPROCESSABLE_ENTITY
    error_code = "upload_size_mismatch"

    def __init__(self, *, expected: int, actual: int) -> None:
        self.expected = expected
        self.actual = actual
        message = f"Uploaded file size mismatch: expected {expected} bytes, got {actual} bytes."
        super().__init__(message)


class UploadPartSizeMismatchError(ApplicationError):
    """Размер загруженной части не совпадает с ожидаемым размером части."""

    status_code = HTTPStatus.UNPROCESSABLE_ENTITY
    error_code = "upload_part_size_mismatch"

    def __init__(self, part_number: int, *, expected_size: int, actual_size: int) -> None:
        self.part_number = part_number
        self.expected_size = expected_size
        self.actual_size = actual_size
        message = (
            f"Multipart upload part {part_number} size mismatch: "
            f"expected {expected_size} bytes, got {actual_size} bytes."
        )
        super().__init__(message)


class MissingUploadPartError(ApplicationError):
    """Часть из манифеста завершения отсутствует в хранилище."""

    status_code = HTTPStatus.UNPROCESSABLE_ENTITY
    error_code = "missing_upload_part"

    def __init__(self, part_number: int) -> None:
        self.part_number = part_number
        message = f"Multipart upload part {part_number} is missing in storage."
        super().__init__(message)


class MultipartUploadNotFoundError(ApplicationError):
    """Многочастная загрузка в хранилище не найдена или уже закрыта."""

    status_code = HTTPStatus.NOT_FOUND
    error_code = "multipart_upload_not_found"

    def __init__(self, storage_key: str, upload_id: str) -> None:
        self.storage_key = storage_key
        self.upload_id = upload_id
        super().__init__(f"Multipart upload {upload_id!r} for key {storage_key!r} not found.")


class StoragePreconditionFailedError(ApplicationError):
    """Нарушено предусловие записи/завершения объекта в хранилище."""

    status_code = HTTPStatus.CONFLICT
    error_code = "storage_precondition_failed"

    def __init__(self, message: str = "Storage precondition failed.") -> None:
        super().__init__(message)


class UploadFinalizationUncertainError(ApplicationError):
    """Невозможно достоверно определить результат завершения загрузки."""

    status_code = HTTPStatus.CONFLICT
    error_code = "upload_finalization_uncertain"

    def __init__(self, upload_id: UUID, message: str) -> None:
        self.upload_id = upload_id
        super().__init__(message)
