from collections.abc import Sequence

from ddf.application.storage import UploadedMultipartPart
from ddf.domain.exceptions import InvalidStateError

from src.domain.uploads.logic import calculate_expected_part_size
from src.domain.uploads.models import UploadSession

from .exceptions import MissingUploadPartError, UploadPartMismatchError, UploadPartSizeMismatchError


def _normalize_etag(etag: str) -> str:
    """В S3-совместимых хранилищах значения ETag могут быть заключены в кавычки,
    тогда как клиенты зачастую отправляют их без кавычек.
    """
    return etag.strip().strip('"')


def validate_upload_parts(upload: UploadSession, uploaded_parts: Sequence[UploadedMultipartPart]) -> None:
    """Сравнивает фактическое состояние хранилища с заявленными данными клиента."""

    if upload.completion_parts is None:
        raise InvalidStateError("Missing completion intent.")

    parts = {part.part_number: part for part in uploaded_parts}

    for number, etag in upload.completion_parts:
        if (part := parts.get(number)) is None:
            raise MissingUploadPartError(number)

        if _normalize_etag(part.etag) != _normalize_etag(etag):
            raise UploadPartMismatchError(number, expected_etag=etag, actual_etag=part.etag)

        if part.size_bytes != (expected_part_size := calculate_expected_part_size(upload, number)):
            raise UploadPartSizeMismatchError(
                number,
                expected_size=expected_part_size,
                actual_size=part.size_bytes,
            )
