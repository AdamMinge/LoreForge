"""GM-private lore entries and typed relations (Phase 0 spike).

A stand-in for the Phase 1 entity registry, used to prove that private source
content and published snapshots stay separate. All fields are GM-only.
"""

import uuid
from datetime import datetime

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    String,
    Text,
    UniqueConstraint,
    func,
)
from sqlalchemy.orm import Mapped, mapped_column

from loreforge_api.db import Base, created_at_column, id_column


class LoreEntry(Base):
    __tablename__ = "lore_entry"
    __table_args__ = (UniqueConstraint("campaign_id", "id"),)

    id: Mapped[uuid.UUID] = id_column()
    campaign_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("campaign.id"), index=True)
    title: Mapped[str] = mapped_column(String(200))
    summary: Mapped[str] = mapped_column(Text, default="", server_default="")
    body: Mapped[str] = mapped_column(Text, default="", server_default="")
    gm_secret: Mapped[str] = mapped_column(Text, default="", server_default="")
    created_at: Mapped[datetime] = created_at_column()
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )
    revision: Mapped[int] = mapped_column(default=1, server_default="1")


class LoreRelation(Base):
    """Directional typed link. Hidden from players unless ``player_visible``."""

    __tablename__ = "lore_relation"
    __table_args__ = (
        ForeignKeyConstraint(
            ["campaign_id", "from_entry_id"], ["lore_entry.campaign_id", "lore_entry.id"]
        ),
        ForeignKeyConstraint(
            ["campaign_id", "to_entry_id"], ["lore_entry.campaign_id", "lore_entry.id"]
        ),
        CheckConstraint("from_entry_id <> to_entry_id", name="not_self"),
    )

    id: Mapped[uuid.UUID] = id_column()
    campaign_id: Mapped[uuid.UUID] = mapped_column(index=True)
    from_entry_id: Mapped[uuid.UUID] = mapped_column()
    to_entry_id: Mapped[uuid.UUID] = mapped_column()
    label: Mapped[str] = mapped_column(String(100))
    player_visible: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false")
    created_at: Mapped[datetime] = created_at_column()


class LoreEntryRevision(Base):
    """Immutable full copy of a lore entry at each revision (append-only by trigger)."""

    __tablename__ = "lore_entry_revision"
    __table_args__ = (
        UniqueConstraint("entry_id", "revision"),
        ForeignKeyConstraint(
            ["campaign_id", "entry_id"], ["lore_entry.campaign_id", "lore_entry.id"]
        ),
        CheckConstraint("kind IN ('baseline', 'create', 'update', 'restore')", name="kind"),
    )

    id: Mapped[uuid.UUID] = id_column()
    campaign_id: Mapped[uuid.UUID] = mapped_column(index=True)
    entry_id: Mapped[uuid.UUID] = mapped_column()
    revision: Mapped[int] = mapped_column()
    kind: Mapped[str] = mapped_column(String(16))
    title: Mapped[str] = mapped_column(String(200))
    summary: Mapped[str] = mapped_column(Text)
    body: Mapped[str] = mapped_column(Text)
    gm_secret: Mapped[str] = mapped_column(Text)
    restored_from: Mapped[int | None] = mapped_column()
    operation_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("operation.id"))
    actor_account_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("account.id"))
    recorded_at: Mapped[datetime] = created_at_column()
