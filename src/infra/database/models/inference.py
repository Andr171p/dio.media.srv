from typing import Any

from uuid import UUID

from ddf.infra.database.sqlalchemy import Base, EntityMixin
from ddf.infra.database.sqlalchemy.types import DatetimeTzNull, Str255
from sqlalchemy import ForeignKey, Integer, String, Text, UniqueConstraint, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.dialects.postgresql import UUID as PG_UUID
from sqlalchemy.orm import Mapped, mapped_column


class InferenceCallOrm(Base, EntityMixin):
    __tablename__ = "inference_calls"

    job_id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("processing_jobs.id", ondelete="RESTRICT"),
        nullable=False,
    )

    step: Mapped[Str255]
    attempt: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("1"))

    provider: Mapped[Str255]
    model: Mapped[Str255]
    actual_model: Mapped[str | None] = mapped_column(String(255), nullable=True)

    status: Mapped[str] = mapped_column(String(32), nullable=False)

    provider_request_id: Mapped[str | None] = mapped_column(String(255), nullable=True)
    result_key: Mapped[str | None] = mapped_column(Text, nullable=True)

    usage: Mapped[dict[str, Any] | None] = mapped_column(JSONB, nullable=True)

    finished_at: Mapped[DatetimeTzNull]
    failure_code: Mapped[str | None] = mapped_column(String(64), nullable=True)

    revision: Mapped[int] = mapped_column(Integer, nullable=False, default=1, server_default=text("1"))

    __table_args__ = (
        UniqueConstraint("job_id", "step", "attempt", name="uq_inference_calls_job_step_attempt"),
    )
