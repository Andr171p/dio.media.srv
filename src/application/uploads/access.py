from uuid import UUID

from src.application.assets.access import ensure_scope_access
from src.application.assets.repositories import AssetRepository
from src.application.auth import Auth
from src.domain.assets.vo import AssetScope
from src.domain.uploads.exceptions import UploadNotFoundError
from src.domain.uploads.models import UploadSession

from .repositories import UploadSessionRepository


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
