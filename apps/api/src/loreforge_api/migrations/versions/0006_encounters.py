"""Encounters, participants and append-only mechanical events.

Revision ID: 0006_encounters
Revises: 0005_dice_rolls
Create Date: 2026-12-07 10:00:00
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0006_encounters"
down_revision: str | Sequence[str] | None = "0005_dice_rolls"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_APPEND_ONLY_FN = """
CREATE FUNCTION mechanical_event_immutable() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    RAISE EXCEPTION 'mechanical_event is append-only';
END;
$$;
"""


def upgrade() -> None:
    op.create_table(
        "encounter",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("campaign_id", sa.Uuid(), nullable=False),
        sa.Column("name", sa.String(length=200), nullable=False),
        sa.Column("status", sa.String(length=16), server_default="planned", nullable=False),
        sa.Column("round", sa.Integer(), server_default="0", nullable=False),
        sa.Column("turn_index", sa.Integer(), server_default="0", nullable=False),
        sa.Column("revision", sa.Integer(), server_default="1", nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint("round >= 0 AND turn_index >= 0", name=op.f("ck_encounter_progress")),
        sa.CheckConstraint(
            "status IN ('planned', 'active', 'ended')", name=op.f("ck_encounter_status")
        ),
        sa.ForeignKeyConstraint(
            ["campaign_id"], ["campaign.id"], name=op.f("fk_encounter_campaign_id_campaign")
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_encounter")),
        sa.UniqueConstraint("campaign_id", "id", name=op.f("uq_encounter_campaign_id_id")),
    )
    op.create_index(op.f("ix_encounter_campaign_id"), "encounter", ["campaign_id"])
    op.create_table(
        "encounter_participant",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("campaign_id", sa.Uuid(), nullable=False),
        sa.Column("encounter_id", sa.Uuid(), nullable=False),
        sa.Column("name", sa.String(length=200), nullable=False),
        sa.Column("character_id", sa.Uuid(), nullable=True),
        sa.Column("initiative", sa.Integer(), nullable=True),
        sa.Column("initiative_modifier", sa.Integer(), nullable=False),
        sa.Column("tie_break", sa.Integer(), server_default="0", nullable=False),
        sa.Column("hp_current", sa.Integer(), nullable=False),
        sa.Column("hp_max", sa.Integer(), nullable=False),
        sa.Column("hp_temp", sa.Integer(), server_default="0", nullable=False),
        sa.CheckConstraint(
            "hp_max BETWEEN 1 AND 9999 AND hp_current BETWEEN 0 AND hp_max "
            "AND hp_temp BETWEEN 0 AND 9999",
            name=op.f("ck_encounter_participant_hit_points"),
        ),
        sa.ForeignKeyConstraint(
            ["campaign_id", "character_id"],
            ["player_character.campaign_id", "player_character.id"],
            name=op.f("fk_encounter_participant_campaign_id_character_id_player_character"),
        ),
        sa.ForeignKeyConstraint(
            ["campaign_id", "encounter_id"],
            ["encounter.campaign_id", "encounter.id"],
            name=op.f("fk_encounter_participant_campaign_id_encounter_id_encounter"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_encounter_participant")),
    )
    op.create_index(
        "ix_encounter_participant_encounter_id", "encounter_participant", ["encounter_id"]
    )
    op.create_table(
        "mechanical_event",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("campaign_id", sa.Uuid(), nullable=False),
        sa.Column("encounter_id", sa.Uuid(), nullable=False),
        sa.Column("participant_id", sa.Uuid(), nullable=True),
        sa.Column("kind", sa.String(length=32), nullable=False),
        sa.Column("actor_account_id", sa.Uuid(), nullable=False),
        sa.Column("operation_id", sa.Uuid(), nullable=False),
        sa.Column("rules_version", sa.String(length=32), nullable=False),
        sa.Column("inputs", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("random", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("before", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("after", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("reason", sa.Text(), nullable=True),
        sa.Column(
            "recorded_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["actor_account_id"],
            ["account.id"],
            name=op.f("fk_mechanical_event_actor_account_id_account"),
        ),
        sa.ForeignKeyConstraint(
            ["campaign_id", "encounter_id"],
            ["encounter.campaign_id", "encounter.id"],
            name=op.f("fk_mechanical_event_campaign_id_encounter_id_encounter"),
        ),
        sa.ForeignKeyConstraint(
            ["operation_id"],
            ["operation.id"],
            name=op.f("fk_mechanical_event_operation_id_operation"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_mechanical_event")),
    )
    op.create_index("ix_mechanical_event_encounter_id", "mechanical_event", ["encounter_id"])
    op.execute(_APPEND_ONLY_FN)
    op.execute(
        "CREATE TRIGGER mechanical_event_no_update_delete BEFORE UPDATE OR DELETE "
        "ON mechanical_event FOR EACH ROW EXECUTE FUNCTION mechanical_event_immutable()"
    )
    op.execute(
        "CREATE TRIGGER mechanical_event_no_truncate BEFORE TRUNCATE ON mechanical_event "
        "FOR EACH STATEMENT EXECUTE FUNCTION mechanical_event_immutable()"
    )


def downgrade() -> None:
    op.execute("DROP TRIGGER IF EXISTS mechanical_event_no_truncate ON mechanical_event")
    op.execute("DROP TRIGGER IF EXISTS mechanical_event_no_update_delete ON mechanical_event")
    op.execute("DROP FUNCTION IF EXISTS mechanical_event_immutable()")
    op.drop_index("ix_mechanical_event_encounter_id", table_name="mechanical_event")
    op.drop_table("mechanical_event")
    op.drop_index("ix_encounter_participant_encounter_id", table_name="encounter_participant")
    op.drop_table("encounter_participant")
    op.drop_index(op.f("ix_encounter_campaign_id"), table_name="encounter")
    op.drop_table("encounter")
