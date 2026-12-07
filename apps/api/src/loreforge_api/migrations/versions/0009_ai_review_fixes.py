"""AI job start time and an indexed lore retrieval vector (P0-06 review).

Revision ID: 0009_ai_review_fixes
Revises: 0008_ai_jobs
Create Date: 2026-12-07 18:00:00
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0009_ai_review_fixes"
down_revision: str | Sequence[str] | None = "0008_ai_jobs"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# Frozen copy of lore.models.RETRIEVAL_DOCUMENT at this revision.
RETRIEVAL_DOCUMENT = (
    "to_tsvector('simple'::regconfig, lower(translate("
    "title || ' ' || summary || ' ' || body, "
    "'ąćęłńóśźżĄĆĘŁŃÓŚŹŻ', 'acelnoszzACELNOSZZ')))"
)


def upgrade() -> None:
    op.add_column("ai_job", sa.Column("started_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column(
        "lore_entry",
        sa.Column(
            "retrieval_vector",
            postgresql.TSVECTOR(),
            sa.Computed(RETRIEVAL_DOCUMENT, persisted=True),
            nullable=False,
        ),
    )
    op.create_index(
        "ix_lore_entry_retrieval_vector",
        "lore_entry",
        ["retrieval_vector"],
        unique=False,
        postgresql_using="gin",
    )


def downgrade() -> None:
    op.drop_index("ix_lore_entry_retrieval_vector", table_name="lore_entry", postgresql_using="gin")
    op.drop_column("lore_entry", "retrieval_vector")
    op.drop_column("ai_job", "started_at")
