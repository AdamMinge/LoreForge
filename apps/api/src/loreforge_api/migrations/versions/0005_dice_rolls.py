"""Server-authoritative dice rolls and manual roll reports (append-only).

Revision ID: 0005_dice_rolls
Revises: 0004_operations_revisions
Create Date: 2026-12-07 09:00:00
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0005_dice_rolls"
down_revision: str | Sequence[str] | None = "0004_operations_revisions"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_APPEND_ONLY_FN = """
CREATE FUNCTION dice_roll_immutable() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    RAISE EXCEPTION 'dice_roll is append-only';
END;
$$;
"""


def upgrade() -> None:
    op.create_table(
        "dice_roll",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("campaign_id", sa.Uuid(), nullable=False),
        sa.Column("actor_account_id", sa.Uuid(), nullable=False),
        sa.Column("character_id", sa.Uuid(), nullable=True),
        sa.Column("kind", sa.String(length=16), nullable=False),
        sa.Column("expression", sa.String(length=32), nullable=True),
        sa.Column("dice", postgresql.ARRAY(sa.Integer()), nullable=False),
        sa.Column("modifier", sa.Integer(), nullable=False),
        sa.Column("total", sa.Integer(), nullable=False),
        sa.Column("rules_version", sa.String(length=32), nullable=False),
        sa.Column("operation_id", sa.Uuid(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint("kind IN ('server', 'manual')", name=op.f("ck_dice_roll_kind")),
        sa.CheckConstraint(
            "kind = 'manual' OR expression IS NOT NULL",
            name=op.f("ck_dice_roll_server_has_expression"),
        ),
        sa.ForeignKeyConstraint(
            ["actor_account_id"], ["account.id"], name=op.f("fk_dice_roll_actor_account_id_account")
        ),
        sa.ForeignKeyConstraint(
            ["campaign_id"], ["campaign.id"], name=op.f("fk_dice_roll_campaign_id_campaign")
        ),
        sa.ForeignKeyConstraint(
            ["campaign_id", "character_id"],
            ["player_character.campaign_id", "player_character.id"],
            name=op.f("fk_dice_roll_campaign_id_character_id_player_character"),
        ),
        sa.ForeignKeyConstraint(
            ["operation_id"], ["operation.id"], name=op.f("fk_dice_roll_operation_id_operation")
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_dice_roll")),
    )
    op.create_index(
        "ix_dice_roll_campaign_id_created_at", "dice_roll", ["campaign_id", "created_at"]
    )
    op.execute(_APPEND_ONLY_FN)
    op.execute(
        "CREATE TRIGGER dice_roll_no_update_delete BEFORE UPDATE OR DELETE ON dice_roll "
        "FOR EACH ROW EXECUTE FUNCTION dice_roll_immutable()"
    )
    op.execute(
        "CREATE TRIGGER dice_roll_no_truncate BEFORE TRUNCATE ON dice_roll "
        "FOR EACH STATEMENT EXECUTE FUNCTION dice_roll_immutable()"
    )


def downgrade() -> None:
    op.execute("DROP TRIGGER IF EXISTS dice_roll_no_truncate ON dice_roll")
    op.execute("DROP TRIGGER IF EXISTS dice_roll_no_update_delete ON dice_roll")
    op.execute("DROP FUNCTION IF EXISTS dice_roll_immutable()")
    op.drop_index("ix_dice_roll_campaign_id_created_at", table_name="dice_roll")
    op.drop_table("dice_roll")
