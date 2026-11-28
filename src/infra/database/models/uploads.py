from typing import Any

from uuid import UUID

from ddf.infra.database.sqlalchemy import Base, EntityMixin
from ddf.infra.database.sqlalchemy.types import DatatimeTz, DatetimeTzNull, Str255
from sqlalchemy import (
    BigInteger,
    ForeignKey,
    Index,
    String,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.dialects.postgresql import UUID as PG_UUID
from sqlalchemy.orm import Mapped, mapped_column

from .mixins import VersionedMixin


class UploadSessionOrm(Base, EntityMixin, VersionedMixin):
    __tablename__ = "upload_sessions"

    asset_id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("assets.id", name="fk_upload_sessions_asset_id", ondelete="RESTRICT"),
        nullable=False,
    )

    organization_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False)
    namespace: Mapped[Str255]

    spec_filename: Mapped[str] = mapped_column(String(512), nullable=False)
    spec_size_bytes: Mapped[int] = mapped_column(BigInteger, nullable=False)
    spec_content_type: Mapped[str | None] = mapped_column(String(255), nullable=True)
    spec_checksum_algorithm: Mapped[str | None] = mapped_column(String(32), nullable=True)
    spec_checksum_value: Mapped[str | None] = mapped_column(String(128), nullable=True)

    mode: Mapped[str] = mapped_column(String(16), nullable=False)
    status: Mapped[str] = mapped_column(String(32), nullable=False)
    expires_at: Mapped[DatatimeTz]

    part_size_bytes: Mapped[int | None] = mapped_column(nullable=True)
    completion_parts: Mapped[list[Any] | None] = mapped_column(JSONB, nullable=True)

    target_storage_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    target_key: Mapped[str | None] = mapped_column(Text, nullable=True)
    target_version_id: Mapped[str | None] = mapped_column(String(255), nullable=True)
    provider_upload_id: Mapped[str | None] = mapped_column(String(255), nullable=True)

    completed_at: Mapped[DatetimeTzNull]

    __table_args__ = (
        UniqueConstraint("asset_id", name="uq_upload_sessions_asset_id"),
        Index("ix_upload_sessions_scope_status", "organization_id", "namespace", "status"),
        Index(
            "ix_upload_sessions_scope_created_at",
            "organization_id",
            "namespace",
            text("created_at DESC"),
            "id",
        ),
        Index(
            "ix_upload_sessions_expiry_queue",
            "expires_at",
            "id",
            postgresql_where=text(
                "status IN ('initializing', 'open') AND deleted_at IS NULL",
            ),
        ),
        Index(
            "ix_upload_sessions_finalizing_queue",
            "updated_at",
            "id",
            postgresql_where=text("status = 'finalizing' AND deleted_at IS NULL"),
        ),
    )
