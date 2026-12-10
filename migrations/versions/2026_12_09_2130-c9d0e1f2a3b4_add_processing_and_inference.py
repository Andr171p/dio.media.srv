"""add_processing_jobs_inference_calls_asset_origin

Revision ID: c9d0e1f2a3b4
Revises: b7c8d9e0f1a2
Create Date: 2026-12-09 21:30:00.000000

"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "c9d0e1f2a3b4"
down_revision: Union[str, Sequence[str], None] = "b7c8d9e0f1a2"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "assets",
        sa.Column("origin", sa.String(length=32), server_default="uploaded", nullable=False),
    )
    op.add_column(
        "assets",
        sa.Column("generated_by_job_id", sa.UUID(), nullable=True),
    )

    op.create_table(
        "processing_jobs",
        sa.Column("asset_id", sa.UUID(), nullable=False),
        sa.Column("organization_id", sa.UUID(), nullable=False),
        sa.Column("namespace", sa.String(length=255), nullable=False),
        sa.Column("operation", sa.String(length=64), nullable=False),
        sa.Column("schema_version", sa.Integer(), server_default=sa.text("1"), nullable=False),
        sa.Column("spec", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column(
            "execution",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'{}'::jsonb"),
            nullable=False,
        ),
        sa.Column("fingerprint", sa.String(length=64), nullable=False),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column("processor_version", sa.String(length=64), nullable=False),
        sa.Column("result_version", sa.Integer(), server_default=sa.text("1"), nullable=False),
        sa.Column("result", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column(
            "artifacts",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'[]'::jsonb"),
            nullable=False,
        ),
        sa.Column("failure_code", sa.String(length=64), nullable=True),
        sa.Column("failure_message", sa.Text(), nullable=True),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("cancellation_requested_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("id", sa.Uuid(), server_default=sa.text("uuid_generate_v7()"), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("version", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.CheckConstraint(
            "status IN ('pending', 'running', 'succeeded', 'failed', 'cancelling', 'cancelled')",
            name="ck_processing_jobs_status",
        ),
        sa.ForeignKeyConstraint(["asset_id"], ["assets.id"], ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_processing_jobs_asset_id", "processing_jobs", ["asset_id"], unique=False)
    op.create_index(
        "uq_processing_jobs_asset_fingerprint_active",
        "processing_jobs",
        ["asset_id", "fingerprint"],
        unique=True,
        postgresql_where=sa.text("status NOT IN ('failed', 'cancelled') AND deleted_at IS NULL"),
    )
    op.create_index(
        "ix_processing_jobs_scope_asset_created_at",
        "processing_jobs",
        ["organization_id", "namespace", "asset_id", sa.literal_column("created_at DESC"), "id"],
        unique=False,
    )
    op.create_index(
        "ix_processing_jobs_asset_unfinished",
        "processing_jobs",
        ["asset_id", "id"],
        unique=False,
        postgresql_where=sa.text("status IN ('pending', 'running', 'cancelling') AND deleted_at IS NULL"),
    )

    op.create_foreign_key(
        "fk_assets_generated_by_job_id",
        "assets",
        "processing_jobs",
        ["generated_by_job_id"],
        ["id"],
        ondelete="RESTRICT",
    )
    op.create_check_constraint(
        "ck_assets_origin",
        "assets",
        "origin IN ('uploaded', 'generated')",
    )
    op.create_check_constraint(
        "ck_assets_origin_provenance",
        "assets",
        "(origin = 'uploaded' AND generated_by_job_id IS NULL) "
        "OR (origin = 'generated' AND generated_by_job_id IS NOT NULL)",
    )

    op.create_table(
        "inference_calls",
        sa.Column("job_id", sa.UUID(), nullable=False),
        sa.Column("step", sa.String(length=255), nullable=False),
        sa.Column("attempt", sa.Integer(), server_default=sa.text("1"), nullable=False),
        sa.Column("provider", sa.String(length=255), nullable=False),
        sa.Column("model", sa.String(length=255), nullable=False),
        sa.Column("actual_model", sa.String(length=255), nullable=True),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column("provider_request_id", sa.String(length=255), nullable=True),
        sa.Column("result_key", sa.Text(), nullable=True),
        sa.Column("usage", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("failure_code", sa.String(length=64), nullable=True),
        sa.Column("revision", sa.Integer(), server_default=sa.text("1"), nullable=False),
        sa.Column("id", sa.Uuid(), server_default=sa.text("uuid_generate_v7()"), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint(
            "status IN ('running', 'succeeded', 'failed', 'unknown')",
            name="ck_inference_calls_status",
        ),
        sa.ForeignKeyConstraint(["job_id"], ["processing_jobs.id"], ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("job_id", "step", "attempt", name="uq_inference_calls_job_step_attempt"),
    )


def downgrade() -> None:
    op.drop_table("inference_calls")
    op.drop_constraint("ck_assets_origin_provenance", "assets", type_="check")
    op.drop_constraint("ck_assets_origin", "assets", type_="check")
    op.drop_constraint("fk_assets_generated_by_job_id", "assets", type_="foreignkey")
    op.drop_index("ix_processing_jobs_asset_unfinished", table_name="processing_jobs")
    op.drop_index("ix_processing_jobs_scope_asset_created_at", table_name="processing_jobs")
    op.drop_index("uq_processing_jobs_asset_fingerprint_active", table_name="processing_jobs")
    op.drop_index("ix_processing_jobs_asset_id", table_name="processing_jobs")
    op.drop_table("processing_jobs")
    op.drop_column("assets", "generated_by_job_id")
    op.drop_column("assets", "origin")
