from typing import Any

from uuid import UUID

from ddf.infra.database.sqlalchemy import Base, EntityMixin
from ddf.infra.database.sqlalchemy.types import DatetimeTzNull, Str255
from sqlalchemy import ForeignKey, Index, Integer, String, Text, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.dialects.postgresql import UUID as PG_UUID
from sqlalchemy.orm import Mapped, mapped_column

from .mixins import VersionedMixin


class ProcessingJobOrm(Base, EntityMixin, VersionedMixin):
    __tablename__ = "processing_jobs"

    asset_id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("assets.id", ondelete="RESTRICT"),
        nullable=False,
    )

    organization_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False)
    namespace: Mapped[Str255]

    operation: Mapped[str] = mapped_column(String(64), nullable=False)
    schema_version: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("1"))

    spec: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    execution: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, server_default=text("'{}'::jsonb"))

    fingerprint: Mapped[str] = mapped_column(String(64), nullable=False)
    status: Mapped[str] = mapped_column(String(32), nullable=False)

    processor_version: Mapped[str] = mapped_column(String(64), nullable=False)
    result_version: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("1"))
    result: Mapped[dict[str, Any] | None] = mapped_column(JSONB, nullable=True)

    artifacts: Mapped[list[Any]] = mapped_column(JSONB, nullable=False, server_default=text("'[]'::jsonb"))

    failure_code: Mapped[str | None] = mapped_column(String(64), nullable=True)
    failure_message: Mapped[str | None] = mapped_column(Text, nullable=True)

    started_at: Mapped[DatetimeTzNull]
    finished_at: Mapped[DatetimeTzNull]
    cancellation_requested_at: Mapped[DatetimeTzNull]

    __table_args__ = (
        Index(
            "uq_processing_jobs_asset_fingerprint_active",
            "asset_id",
            "fingerprint",
            unique=True,
            postgresql_where=text("status IN ('pending', 'running', 'cancelling') AND deleted_at IS NULL"),
        ),
        Index(
            "ix_processing_jobs_scope_asset_created_at",
            "organization_id",
            "namespace",
            "asset_id",
            text("created_at DESC"),
            "id",
        ),
        Index(
            "ix_processing_jobs_asset_unfinished",
            "asset_id",
            "id",
            postgresql_where=text("status IN ('pending', 'running', 'cancelling') AND deleted_at IS NULL"),
        ),
        Index("ix_processing_jobs_asset_id", "asset_id"),
    )
