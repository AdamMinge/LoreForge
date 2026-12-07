"""Order mechanical events by an explicit per-encounter sequence; tie participant refs.

``recorded_at`` defaults to the transaction start, so it cannot order events applied by
overlapping transactions. ``sequence`` is the encounter revision the event produced,
unique per encounter: the database itself enforces one event per state change.

Revision ID: 0007_mechanical_event_sequence
Revises: 0006_encounters
Create Date: 2026-12-07 13:00:00
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0007_mechanical_event_sequence"
down_revision: str | Sequence[str] | None = "0006_encounters"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_FK = "fk_mechanical_event_encounter_id_participant_id_encounter_participant"


def upgrade() -> None:
    op.add_column("mechanical_event", sa.Column("sequence", sa.Integer(), nullable=True))
    # Existing (pre-fix, development-only) events: best-effort order by time, then ID.
    op.execute("ALTER TABLE mechanical_event DISABLE TRIGGER mechanical_event_no_update_delete")
    op.execute(
        """
        UPDATE mechanical_event AS m SET sequence = s.n
        FROM (
            SELECT id, row_number() OVER (PARTITION BY encounter_id ORDER BY recorded_at, id) AS n
            FROM mechanical_event
        ) AS s
        WHERE m.id = s.id
        """
    )
    op.execute("ALTER TABLE mechanical_event ENABLE TRIGGER mechanical_event_no_update_delete")
    op.alter_column("mechanical_event", "sequence", nullable=False)
    op.create_unique_constraint(
        op.f("uq_mechanical_event_encounter_id_sequence"),
        "mechanical_event",
        ["encounter_id", "sequence"],
    )
    op.create_unique_constraint(
        op.f("uq_encounter_participant_encounter_id_id"),
        "encounter_participant",
        ["encounter_id", "id"],
    )
    op.create_foreign_key(
        op.f(_FK),
        "mechanical_event",
        "encounter_participant",
        ["encounter_id", "participant_id"],
        ["encounter_id", "id"],
    )


def downgrade() -> None:
    op.drop_constraint(op.f(_FK), "mechanical_event", type_="foreignkey")
    op.drop_constraint(
        op.f("uq_encounter_participant_encounter_id_id"), "encounter_participant", type_="unique"
    )
    op.drop_constraint(
        op.f("uq_mechanical_event_encounter_id_sequence"), "mechanical_event", type_="unique"
    )
    op.drop_column("mechanical_event", "sequence")
