"""AI job worker lease, bounded runs, backoff and cancellation (P0-07, ADR-0010).

Revision ID: 0010_ai_job_worker
Revises: 0009_ai_review_fixes
Create Date: 2026-12-07 20:00:00
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0010_ai_job_worker"
down_revision: str | Sequence[str] | None = "0009_ai_review_fixes"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("ai_job", sa.Column("lease_owner", sa.String(length=100), nullable=True))
    op.add_column(
        "ai_job", sa.Column("lease_expires_at", sa.DateTime(timezone=True), nullable=True)
    )
    op.add_column(
        "ai_job", sa.Column("run_count", sa.Integer(), server_default="0", nullable=False)
    )
    op.add_column(
        "ai_job",
        sa.Column(
            "available_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
    )
    op.add_column(
        "ai_job",
        sa.Column("cancel_requested", sa.Boolean(), server_default="false", nullable=False),
    )
    op.drop_constraint(op.f("ck_ai_job_status"), "ai_job", type_="check")
    op.create_check_constraint(
        op.f("ck_ai_job_status"),
        "ai_job",
        "status IN ('queued', 'running', 'succeeded', 'failed', 'cancelled')",
    )
    op.create_index("ix_ai_job_status_available_at", "ai_job", ["status", "available_at"])


def downgrade() -> None:
    op.drop_index("ix_ai_job_status_available_at", table_name="ai_job")
    op.execute("UPDATE ai_job SET status = 'failed' WHERE status = 'cancelled'")
    op.drop_constraint(op.f("ck_ai_job_status"), "ai_job", type_="check")
    op.create_check_constraint(
        op.f("ck_ai_job_status"), "ai_job", "status IN ('queued', 'running', 'succeeded', 'failed')"
    )
    for column in ("cancel_requested", "available_at", "run_count", "lease_expires_at"):
        op.drop_column("ai_job", column)
    op.drop_column("ai_job", "lease_owner")
