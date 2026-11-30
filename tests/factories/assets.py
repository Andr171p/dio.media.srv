from datetime import UTC, datetime
from uuid import UUID, uuid4

from src.domain.assets.models import Asset
from src.domain.assets.types import AssetStatus
from src.domain.assets.vo import AssetScope, BlobRef, FileMeta

DEFAULT_STORAGE_ID = "primary"
DEFAULT_BLOB_KEY = "org/ns/object.bin"
DEFAULT_NAMESPACE = "default"


def build_asset_scope(
    *,
    organization_id: UUID | None = None,
    namespace: str = DEFAULT_NAMESPACE,
) -> AssetScope:
    return AssetScope(
        organization_id=organization_id or uuid4(),
        namespace=namespace,
    )


def build_file_meta(
    *,
    filename: str = "photo.jpg",
    content_type: str = "image/jpeg",
    size_bytes: int = 1024,
    checksum=None,
) -> FileMeta:
    return FileMeta(
        filename=filename,
        content_type=content_type,
        size_bytes=size_bytes,
        checksum=checksum,
    )


def build_blob_ref(
    *,
    storage_id: str = DEFAULT_STORAGE_ID,
    key: str = DEFAULT_BLOB_KEY,
    version_id: str | None = None,
) -> BlobRef:
    return BlobRef(storage_id=storage_id, key=key, version_id=version_id)


def build_asset(
    *,
    scope: AssetScope | None = None,
    status: AssetStatus = AssetStatus.PENDING,
    created_by: UUID | None = None,
    meta: FileMeta | None = None,
    blob: BlobRef | None = None,
    ready_at: datetime | None = None,
    deletion_requested_at: datetime | None = None,
    asset_id: UUID | None = None,
) -> Asset:
    asset = Asset(
        scope=scope or build_asset_scope(),
        status=status,
        created_by=created_by or uuid4(),
        meta=meta,
        blob=blob,
        ready_at=ready_at,
        deletion_requested_at=deletion_requested_at,
    )
    if asset_id is not None:
        asset.id = asset_id
    return asset


def build_quarantined_asset(*, now: datetime | None = None, **kwargs) -> Asset:
    now = now or datetime.now(UTC)
    meta = kwargs.pop("meta", None) or build_file_meta()
    blob = kwargs.pop("blob", None) or build_blob_ref()
    asset = build_asset(status=AssetStatus.PENDING, meta=None, blob=None, **kwargs)
    asset.mark_uploaded(meta=meta, blob=blob)
    return asset


def build_ready_asset(*, now: datetime | None = None, report=None, **kwargs) -> Asset:
    from tests.factories.security import build_security_report

    now = now or datetime.now(UTC)
    asset = build_quarantined_asset(now=now, **kwargs)
    if report is None:
        scanned_bytes = asset.meta.size_bytes if asset.meta is not None else 1024
        report = build_security_report(
            blob=asset.blob,
            scanned_at=now,
            signature_database_at=now,
            scanned_bytes=scanned_bytes,
        )
    asset.mark_ready(now=now, report=report)
    return asset
