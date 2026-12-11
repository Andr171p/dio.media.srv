"""Narrow processing fingerprint unique index to unfinished jobs only.

Revision ID: d1e2f3a4b5c6
Revises: c9d0e1f2a3b4
Create Date: 2026-12-10 14:30:00.000000
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "d1e2f3a4b5c6"
down_revision: str | None = "c9d0e1f2a3b4"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.drop_index("uq_processing_jobs_asset_fingerprint_active", table_name="processing_jobs")
    op.create_index(
        "uq_processing_jobs_asset_fingerprint_active",
        "processing_jobs",
        ["asset_id", "fingerprint"],
        unique=True,
        postgresql_where=sa.text("status IN ('pending', 'running', 'cancelling') AND deleted_at IS NULL"),
    )


def downgrade() -> None:
    op.drop_index("uq_processing_jobs_asset_fingerprint_active", table_name="processing_jobs")
    op.create_index(
        "uq_processing_jobs_asset_fingerprint_active",
        "processing_jobs",
        ["asset_id", "fingerprint"],
        unique=True,
        postgresql_where=sa.text("status NOT IN ('failed', 'cancelled') AND deleted_at IS NULL"),
    )
