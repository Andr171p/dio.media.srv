from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

from src.application.uploads.config import MiB, UploadConfig
from src.domain.assets.vo import BlobRef
from src.domain.uploads.models import UploadSession
from src.domain.uploads.types import UploadMode, UploadStatus
from src.domain.uploads.vo import UploadSpec, UploadTarget

from .assets import build_asset_scope, build_blob_ref

DEFAULT_UPLOAD_CONFIG = UploadConfig()
DEFAULT_SESSION_TTL = DEFAULT_UPLOAD_CONFIG.session_ttl
DEFAULT_PART_SIZE = DEFAULT_UPLOAD_CONFIG.multipart_part_size_bytes
DEFAULT_MULTIPART_THRESHOLD = DEFAULT_UPLOAD_CONFIG.multipart_threshold_bytes


def fixed_now() -> datetime:
    return datetime(2026, 6, 1, 12, 0, 0, tzinfo=UTC)


def build_upload_spec(
    *,
    filename: str = "upload.bin",
    size_bytes: int = 1024,
    content_type: str | None = "application/octet-stream",
    checksum=None,
) -> UploadSpec:
    return UploadSpec(
        filename=filename,
        size_bytes=size_bytes,
        content_type=content_type,
        checksum=checksum,
    )


def build_upload_target(
    *,
    blob: BlobRef | None = None,
    provider_upload_id: str | None = None,
) -> UploadTarget:
    return UploadTarget(blob=blob or build_blob_ref(), provider_upload_id=provider_upload_id)


def build_upload_session(
    *,
    asset_id: UUID | None = None,
    scope=None,
    spec: UploadSpec | None = None,
    mode: UploadMode = UploadMode.SINGLE,
    status: UploadStatus = UploadStatus.INITIALIZING,
    expires_at: datetime | None = None,
    now: datetime | None = None,
    part_size_bytes: int | None = None,
    target: UploadTarget | None = None,
    completion_parts=None,
    completed_at: datetime | None = None,
    upload_id: UUID | None = None,
) -> UploadSession:
    now = now or fixed_now()
    session = UploadSession(
        asset_id=asset_id or uuid4(),
        scope=scope or build_asset_scope(),
        spec=spec or build_upload_spec(),
        mode=mode,
        status=status,
        expires_at=expires_at or (now + DEFAULT_SESSION_TTL),
        part_size_bytes=part_size_bytes,
        completion_parts=completion_parts,
        target=target,
        completed_at=completed_at,
    )
    if upload_id is not None:
        session.id = upload_id
    return session


def build_single_upload_session(**kwargs) -> UploadSession:
    return build_upload_session(mode=UploadMode.SINGLE, part_size_bytes=None, **kwargs)


def build_multipart_upload_session(
    *,
    size_bytes: int | None = None,
    part_size_bytes: int = DEFAULT_PART_SIZE,
    **kwargs,
) -> UploadSession:
    size_bytes = size_bytes if size_bytes is not None else part_size_bytes * 3
    spec = kwargs.pop("spec", None) or build_upload_spec(size_bytes=size_bytes)
    return build_upload_session(
        mode=UploadMode.MULTIPART,
        spec=spec,
        part_size_bytes=part_size_bytes,
        **kwargs,
    )


def open_single_session(session: UploadSession, *, now: datetime | None = None) -> UploadSession:
    now = now or fixed_now()
    session.open(target=build_upload_target(provider_upload_id=None), now=now)
    return session


def open_multipart_session(
    session: UploadSession,
    *,
    now: datetime | None = None,
    provider_upload_id: str = "provider-upload-1",
) -> UploadSession:
    now = now or fixed_now()
    session.open(
        target=build_upload_target(provider_upload_id=provider_upload_id),
        now=now,
    )
    return session


def build_expired_initializing_session(*, now: datetime | None = None) -> UploadSession:
    now = now or fixed_now()
    return build_single_upload_session(
        now=now,
        expires_at=now - timedelta(seconds=1),
    )


def build_open_single_session(*, now: datetime | None = None, **kwargs) -> UploadSession:
    session = build_single_upload_session(now=now, **kwargs)
    return open_single_session(session, now=now or fixed_now())


def build_open_multipart_session(*, now: datetime | None = None, **kwargs) -> UploadSession:
    session = build_multipart_upload_session(now=now, **kwargs)
    return open_multipart_session(session, now=now or fixed_now())
