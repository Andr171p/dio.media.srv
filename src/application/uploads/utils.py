from datetime import datetime
from uuid import UUID

from src.application.assets.repositories import AssetRepository
from src.application.auth import Auth
from src.domain.assets.vo import AssetScope
from src.domain.uploads.exceptions import UploadExpiredError, UploadNotFoundError
from src.domain.uploads.models import UploadSession
from src.domain.uploads.types import UploadMode

from .access import ensure_scope_access
from .config import UploadConfig
from .consts import MAX_MULTIPART_PARTS, MIN_MULTIPART_PART_SIZE
from .repositories import UploadSessionRepository


def resolve_upload_mode(size_bytes: int, config: UploadConfig) -> UploadMode:
    return UploadMode.MULTIPART if size_bytes >= config.multipart_threshold_bytes else UploadMode.SINGLE


def resolve_part_size(size_bytes: int, config: UploadConfig) -> int:
    return max(
        MIN_MULTIPART_PART_SIZE,
        config.multipart_part_size_bytes,
        (size_bytes + MAX_MULTIPART_PARTS - 1)
        // MAX_MULTIPART_PARTS,
    )


def resolve_grant_ttl(upload: UploadSession, *, config: UploadConfig, now: datetime) -> int:
    ttl = min(config.grant_ttl, upload.expires_at - now)
    expires_in = int(ttl.total_seconds())

    if expires_in <= 0:
        raise UploadExpiredError()

    return expires_in


async def read_owned_upload(
    auth: Auth,
    upload_id: UUID,
    scope: AssetScope,
    *,
    asset_repository: AssetRepository,
    upload_repository: UploadSessionRepository,
) -> UploadSession:
    """Общая логика чтения загрузки."""

    ensure_scope_access(auth, scope)

    if (upload := await upload_repository.read(upload_id)) is None or upload.scope != scope:
        raise UploadNotFoundError(f"Upload session {upload_id!r} was not found.")

    asset = await asset_repository.read(upload.asset_id)

    if asset is None or asset.scope != scope or asset.created_by != auth.id:
        raise UploadNotFoundError(f"Upload session {upload_id!r} was not found.")

    return upload
