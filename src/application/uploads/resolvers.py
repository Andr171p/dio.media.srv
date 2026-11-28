from datetime import datetime

from src.domain.uploads.exceptions import UploadExpiredError
from src.domain.uploads.models import UploadSession
from src.domain.uploads.types import UploadMode

from .config import UploadConfig
from .consts import MAX_MULTIPART_PARTS, MIN_MULTIPART_PART_SIZE


def resolve_upload_mode(size_bytes: int, config: UploadConfig) -> UploadMode:
    return UploadMode.MULTIPART if size_bytes >= config.multipart_threshold_bytes else UploadMode.SINGLE


def resolve_part_size(size_bytes: int, config: UploadConfig) -> int:
    return max(
        MIN_MULTIPART_PART_SIZE,
        config.multipart_part_size_bytes,
        (size_bytes + MAX_MULTIPART_PARTS - 1) // MAX_MULTIPART_PARTS,
    )


def resolve_grant_ttl(upload: UploadSession, *, config: UploadConfig, now: datetime) -> int:
    ttl = min(config.grant_ttl, upload.expires_at - now)
    expires_in = int(ttl.total_seconds())

    if expires_in <= 0:
        raise UploadExpiredError()

    return expires_in
