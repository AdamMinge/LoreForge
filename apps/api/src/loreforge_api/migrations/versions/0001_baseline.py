"""Baseline: establishes the versioned migration chain.

No domain tables are approved yet; the first tables arrive with P0-02
(accounts, sessions, campaigns, memberships).

Revision ID: 0001_baseline
Revises:
Create Date: 2026-12-06
"""

from collections.abc import Sequence

revision: str = "0001_baseline"
down_revision: str | Sequence[str] | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    pass


def downgrade() -> None:
    pass
