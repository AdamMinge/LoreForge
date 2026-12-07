"""Persisted mechanical outcomes. Rows are append-only (database triggers)."""

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    func,
)
from sqlalchemy.dialects.postgresql import ARRAY, JSONB
from sqlalchemy.orm import Mapped, mapped_column

from loreforge_api.db import Base, created_at_column, id_column


class DiceRoll(Base):
    """A server roll (``kind=server``: the server chose every die) or a labelled manual
    report (``kind=manual``: a member declared a physical result; no dice stored)."""

    __tablename__ = "dice_roll"
    __table_args__ = (
        ForeignKeyConstraint(
            ["campaign_id", "character_id"],
            ["player_character.campaign_id", "player_character.id"],
        ),
        CheckConstraint("kind IN ('server', 'manual')", name="kind"),
        CheckConstraint("kind = 'manual' OR expression IS NOT NULL", name="server_has_expression"),
        Index("ix_dice_roll_campaign_id_created_at", "campaign_id", "created_at"),
    )

    id: Mapped[uuid.UUID] = id_column()
    campaign_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("campaign.id"))
    actor_account_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("account.id"))
    character_id: Mapped[uuid.UUID | None] = mapped_column()
    kind: Mapped[str] = mapped_column(String(16))
    expression: Mapped[str | None] = mapped_column(String(32))
    dice: Mapped[list[int]] = mapped_column(ARRAY(Integer))
    modifier: Mapped[int] = mapped_column()
    total: Mapped[int] = mapped_column()
    rules_version: Mapped[str] = mapped_column(String(32))
    operation_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("operation.id"))
    created_at: Mapped[datetime] = created_at_column()


class Encounter(Base):
    """GM-private combat state. ``revision`` guards every command (expected revision)."""

    __tablename__ = "encounter"
    __table_args__ = (
        UniqueConstraint("campaign_id", "id"),
        CheckConstraint("status IN ('planned', 'active', 'ended')", name="status"),
        CheckConstraint("round >= 0 AND turn_index >= 0", name="progress"),
    )

    id: Mapped[uuid.UUID] = id_column()
    campaign_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("campaign.id"), index=True)
    name: Mapped[str] = mapped_column(String(200))
    status: Mapped[str] = mapped_column(String(16), default="planned", server_default="planned")
    round: Mapped[int] = mapped_column(default=0, server_default="0")
    turn_index: Mapped[int] = mapped_column(default=0, server_default="0")
    revision: Mapped[int] = mapped_column(default=1, server_default="1")
    created_at: Mapped[datetime] = created_at_column()
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )


class EncounterParticipant(Base):
    __tablename__ = "encounter_participant"
    __table_args__ = (
        ForeignKeyConstraint(
            ["campaign_id", "encounter_id"], ["encounter.campaign_id", "encounter.id"]
        ),
        ForeignKeyConstraint(
            ["campaign_id", "character_id"],
            ["player_character.campaign_id", "player_character.id"],
        ),
        CheckConstraint(
            "hp_max BETWEEN 1 AND 9999 AND hp_current BETWEEN 0 AND hp_max "
            "AND hp_temp BETWEEN 0 AND 9999",
            name="hit_points",
        ),
        Index("ix_encounter_participant_encounter_id", "encounter_id"),
        UniqueConstraint("encounter_id", "id"),  # target of event participant references
    )

    id: Mapped[uuid.UUID] = id_column()
    campaign_id: Mapped[uuid.UUID] = mapped_column()
    encounter_id: Mapped[uuid.UUID] = mapped_column()
    name: Mapped[str] = mapped_column(String(200))
    character_id: Mapped[uuid.UUID | None] = mapped_column()
    initiative: Mapped[int | None] = mapped_column()
    initiative_modifier: Mapped[int] = mapped_column()
    tie_break: Mapped[int] = mapped_column(default=0, server_default="0")
    hp_current: Mapped[int] = mapped_column()
    hp_max: Mapped[int] = mapped_column()
    hp_temp: Mapped[int] = mapped_column(default=0, server_default="0")


class MechanicalEvent(Base):
    """One authoritative state transition: inputs, random results, state before/after."""

    __tablename__ = "mechanical_event"
    __table_args__ = (
        ForeignKeyConstraint(
            ["campaign_id", "encounter_id"], ["encounter.campaign_id", "encounter.id"]
        ),
        ForeignKeyConstraint(
            ["encounter_id", "participant_id"],
            ["encounter_participant.encounter_id", "encounter_participant.id"],
        ),
        UniqueConstraint("encounter_id", "sequence"),  # one event per state change
        Index("ix_mechanical_event_encounter_id", "encounter_id"),
    )

    id: Mapped[uuid.UUID] = id_column()
    campaign_id: Mapped[uuid.UUID] = mapped_column()
    encounter_id: Mapped[uuid.UUID] = mapped_column()
    sequence: Mapped[int] = mapped_column()  # the encounter revision this event produced
    participant_id: Mapped[uuid.UUID | None] = mapped_column()
    kind: Mapped[str] = mapped_column(String(32))
    actor_account_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("account.id"))
    operation_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("operation.id"))
    rules_version: Mapped[str] = mapped_column(String(32))
    inputs: Mapped[dict[str, Any]] = mapped_column(JSONB)
    random: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    before: Mapped[dict[str, Any]] = mapped_column(JSONB)
    after: Mapped[dict[str, Any]] = mapped_column(JSONB)
    reason: Mapped[str | None] = mapped_column(Text)
    recorded_at: Mapped[datetime] = created_at_column()
