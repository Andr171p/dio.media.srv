from uuid import UUID

from ddf.domain.exceptions import InvalidStateError

from src.domain.assets.models import Asset
from src.domain.assets.vo import AssetScope

from .exceptions import InvalidUploadPartsError, UploadConflictError, UploadNotFoundError
from .models import UploadSession
from .types import UploadMode
from .vo import UploadSpec


def ensure_same_upload(
    *,
    upload: UploadSession,
    asset: Asset | None,
    scope: AssetScope,
    actor_id: UUID,
    spec: UploadSpec,
) -> None:
    if asset is None or upload.scope != scope or asset.scope != scope or asset.created_by != actor_id:
        raise UploadNotFoundError(f"Upload session {upload.id!r} was not found.")

    if upload.spec != spec:
        raise UploadConflictError(
            f"Upload session {upload.id!r} already exists with different file specifications.",
        )


def validate_part_numbers(upload: UploadSession, numbers: tuple[int, ...]) -> None:
    if upload.mode is not UploadMode.MULTIPART:
        raise InvalidStateError("Upload session is not multipart.")

    if not numbers or len(set(numbers)) != len(numbers):
        raise InvalidUploadPartsError()

    if any(not 1 <= number <= upload.part_count for number in numbers):
        raise InvalidUploadPartsError()


def calculate_expected_part_size(upload: UploadSession, part_number: int) -> int:
    """Возвращает ожидаемый размер части multipart-загрузки в байтах.

    Для всех частей кроме последней размер равен ``upload.part_size_bytes``.
    Для последней части возвращается остаток от деления ``upload.spec.size_bytes``
    на ``upload.part_size_bytes`` (или ``part_size_bytes``, если остаток равен нулю).
    """

    if upload.mode is not UploadMode.MULTIPART:
        raise InvalidStateError("Upload session is not multipart.")

    if upload.part_size_bytes is None or upload.part_size_bytes <= 0:
        raise InvalidStateError("Upload session has no valid multipart plan.")

    part_count = upload.part_count
    if not 1 <= part_number <= part_count:
        raise InvalidUploadPartsError()

    if part_number < part_count:
        return upload.part_size_bytes

    remainder = upload.spec.size_bytes % upload.part_size_bytes
    return upload.part_size_bytes if remainder == 0 else remainder
