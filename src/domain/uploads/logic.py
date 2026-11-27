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
