"""add_asset_security_fields

Revision ID: b7c8d9e0f1a2
Revises: a1b2c3d4e5f6
Create Date: 2026-11-30 18:15:00.000000

"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "b7c8d9e0f1a2"
down_revision: Union[str, Sequence[str], None] = "a1b2c3d4e5f6"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "assets",
        sa.Column("security_report", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
    )
    op.add_column(
        "assets",
        sa.Column("failure_reason", sa.String(length=64), nullable=True),
    )
    op.create_check_constraint(
        "ck_assets_failure_reason",
        "assets",
        "failure_reason IS NULL OR failure_reason IN ("
        "'malware_detected', 'content_not_scannable', 'unsupported_content_type', "
        "'size_mismatch', 'invalid_content', 'processing_failed'"
        ")",
    )


def downgrade() -> None:
    op.drop_constraint("ck_assets_failure_reason", "assets", type_="check")
    op.drop_column("assets", "failure_reason")
    op.drop_column("assets", "security_report")
