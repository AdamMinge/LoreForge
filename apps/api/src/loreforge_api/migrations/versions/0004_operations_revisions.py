"""Operation records (idempotency) and append-only lore entry revisions.

Revision ID: 0004_operations_revisions
Revises: 0003_lore_publication_assets
Create Date: 2026-12-07 01:30:00
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0004_operations_revisions"
down_revision: str | Sequence[str] | None = "0003_lore_publication_assets"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_APPEND_ONLY_FN = """
CREATE FUNCTION lore_entry_revision_immutable() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    RAISE EXCEPTION 'lore_entry_revision is append-only';
END;
$$;
"""


def upgrade() -> None:
    op.create_table(
        "operation",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("operation_id", sa.Uuid(), nullable=False),
        sa.Column("actor_account_id", sa.Uuid(), nullable=False),
        sa.Column("scope", sa.String(length=80), nullable=False),
        sa.Column("request_digest", sa.LargeBinary(length=32), nullable=False),
        sa.Column("result_type", sa.String(length=32), nullable=True),
        sa.Column("result_id", sa.Uuid(), nullable=True),
        sa.Column("http_status", sa.Integer(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["actor_account_id"], ["account.id"], name=op.f("fk_operation_actor_account_id_account")
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_operation")),
        sa.UniqueConstraint(
            "actor_account_id",
            "scope",
            "operation_id",
            name=op.f("uq_operation_actor_account_id_scope_operation_id"),
        ),
    )
    op.create_table(
        "lore_entry_revision",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("campaign_id", sa.Uuid(), nullable=False),
        sa.Column("entry_id", sa.Uuid(), nullable=False),
        sa.Column("revision", sa.Integer(), nullable=False),
        sa.Column("kind", sa.String(length=16), nullable=False),
        sa.Column("title", sa.String(length=200), nullable=False),
        sa.Column("summary", sa.Text(), nullable=False),
        sa.Column("body", sa.Text(), nullable=False),
        sa.Column("gm_secret", sa.Text(), nullable=False),
        sa.Column("restored_from", sa.Integer(), nullable=True),
        sa.Column("operation_id", sa.Uuid(), nullable=True),
        sa.Column("actor_account_id", sa.Uuid(), nullable=True),
        sa.Column(
            "recorded_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "kind IN ('baseline', 'create', 'update', 'restore')",
            name=op.f("ck_lore_entry_revision_kind"),
        ),
        sa.ForeignKeyConstraint(
            ["actor_account_id"],
            ["account.id"],
            name=op.f("fk_lore_entry_revision_actor_account_id_account"),
        ),
        sa.ForeignKeyConstraint(
            ["campaign_id", "entry_id"],
            ["lore_entry.campaign_id", "lore_entry.id"],
            name=op.f("fk_lore_entry_revision_campaign_id_entry_id_lore_entry"),
        ),
        sa.ForeignKeyConstraint(
            ["operation_id"],
            ["operation.id"],
            name=op.f("fk_lore_entry_revision_operation_id_operation"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_lore_entry_revision")),
        sa.UniqueConstraint(
            "entry_id", "revision", name=op.f("uq_lore_entry_revision_entry_id_revision")
        ),
    )
    op.create_index(
        op.f("ix_lore_entry_revision_campaign_id"),
        "lore_entry_revision",
        ["campaign_id"],
        unique=False,
    )
    # Existing entries (P0-03) get their current state as a "baseline" revision; earlier
    # states were never recorded and are not invented.
    op.execute(
        """
        INSERT INTO lore_entry_revision
            (id, campaign_id, entry_id, revision, kind, title, summary, body, gm_secret)
        SELECT gen_random_uuid(), campaign_id, id, revision, 'baseline',
               title, summary, body, gm_secret
        FROM lore_entry
        """
    )
    op.execute(_APPEND_ONLY_FN)
    op.execute(
        "CREATE TRIGGER lore_entry_revision_no_update_delete BEFORE UPDATE OR DELETE "
        "ON lore_entry_revision FOR EACH ROW EXECUTE FUNCTION lore_entry_revision_immutable()"
    )
    op.execute(
        "CREATE TRIGGER lore_entry_revision_no_truncate BEFORE TRUNCATE ON lore_entry_revision "
        "FOR EACH STATEMENT EXECUTE FUNCTION lore_entry_revision_immutable()"
    )


def downgrade() -> None:
    op.execute("DROP TRIGGER IF EXISTS lore_entry_revision_no_truncate ON lore_entry_revision")
    op.execute("DROP TRIGGER IF EXISTS lore_entry_revision_no_update_delete ON lore_entry_revision")
    op.execute("DROP FUNCTION IF EXISTS lore_entry_revision_immutable()")
    op.drop_index(op.f("ix_lore_entry_revision_campaign_id"), table_name="lore_entry_revision")
    op.drop_table("lore_entry_revision")
    op.drop_table("operation")
