from typing import Any

from uuid import UUID

from ddf.infra.database.sqlalchemy import Base, EntityMixin
from ddf.infra.database.sqlalchemy.types import DatetimeTzNull, Str255, UuidNull
from sqlalchemy import BigInteger, Index, String, Text, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.dialects.postgresql import UUID as PG_UUID
from sqlalchemy.orm import Mapped, mapped_column

from .mixins import VersionedMixin


class AssetOrm(Base, EntityMixin, VersionedMixin):
    __tablename__ = "assets"

    organization_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False)
    namespace: Mapped[Str255]
    status: Mapped[str] = mapped_column(String(32), nullable=False)
    origin: Mapped[str] = mapped_column(String(32), nullable=False, server_default=text("'uploaded'"))
    created_by: Mapped[UuidNull]
    generated_by_job_id: Mapped[UuidNull]

    meta_filename: Mapped[str | None] = mapped_column(String(512), nullable=True)
    meta_content_type: Mapped[str | None] = mapped_column(String(255), nullable=True)
    meta_size_bytes: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    meta_checksum_algorithm: Mapped[str | None] = mapped_column(String(32), nullable=True)

    blob_storage_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    blob_key: Mapped[str | None] = mapped_column(Text, nullable=True)
    blob_version_id: Mapped[str | None] = mapped_column(String(255), nullable=True)

    security_report: Mapped[dict[str, Any] | None] = mapped_column(JSONB, nullable=True)
    failure_reason: Mapped[str | None] = mapped_column(String(64), nullable=True)

    ready_at: Mapped[DatetimeTzNull]
    deletion_requested_at: Mapped[DatetimeTzNull]

    __table_args__ = (
        Index("ix_assets_scope_status", "organization_id", "namespace", "status"),
        Index(
            "ix_assets_scope_created_at",
            "organization_id",
            "namespace",
            text("created_at DESC"),
            "id",
        ),
        Index(
            "ix_assets_processing_queue",
            "status",
            "created_at",
            postgresql_where=text("status IN ('pending', 'quarantined') AND deleted_at IS NULL"),
        ),
        Index(
            "ix_assets_deletion_queue",
            "deletion_requested_at",
            "id",
            postgresql_where=text("status = 'deleting' AND deleted_at IS NULL"),
        ),
        Index(
            "ix_assets_created_by",
            "created_by",
            postgresql_where=text("created_by IS NOT NULL"),
        ),
    )
