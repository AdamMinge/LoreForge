"""Explicit publications: GM-approved snapshots of allowlisted fields for an audience.

Snapshots are copied at publish time and never follow private source edits.
"""

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import (
    CheckConstraint,
    Computed,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    String,
    Text,
    UniqueConstraint,
    func,
)
from sqlalchemy.dialects.postgresql import JSONB, TSVECTOR
from sqlalchemy.orm import Mapped, mapped_column

from loreforge_api.db import Base, id_column


class Publication(Base):
    __tablename__ = "publication"
    __table_args__ = (
        UniqueConstraint("campaign_id", "id"),
        ForeignKeyConstraint(
            ["campaign_id", "source_id"], ["lore_entry.campaign_id", "lore_entry.id"]
        ),
        ForeignKeyConstraint(["campaign_id", "asset_id"], ["asset.campaign_id", "asset.id"]),
        CheckConstraint("source_type IN ('lore_entry')", name="source_type"),
        CheckConstraint("audience IN ('all_players', 'selected')", name="audience"),
        CheckConstraint("status IN ('published', 'unpublished')", name="status"),
        Index("ix_publication_search_vector", "search_vector", postgresql_using="gin"),
    )

    id: Mapped[uuid.UUID] = id_column()
    campaign_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("campaign.id"), index=True)
    source_type: Mapped[str] = mapped_column(String(32), default="lore_entry")
    source_id: Mapped[uuid.UUID] = mapped_column(index=True)
    source_revision: Mapped[int] = mapped_column()
    snapshot: Mapped[dict[str, Any]] = mapped_column(JSONB)
    # Plain text of the snapshot only; the sole input to player search.
    search_text: Mapped[str] = mapped_column(Text, default="", server_default="")
    search_vector: Mapped[str] = mapped_column(
        TSVECTOR, Computed("to_tsvector('simple'::regconfig, search_text)", persisted=True)
    )
    asset_id: Mapped[uuid.UUID | None] = mapped_column()
    audience: Mapped[str] = mapped_column(String(16))
    status: Mapped[str] = mapped_column(String(16), default="published")
    revision: Mapped[int] = mapped_column(default=1, server_default="1")
    published_by: Mapped[uuid.UUID] = mapped_column(ForeignKey("account.id"))
    published_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )


class PublicationAudience(Base):
    """Targeted audience entry: one membership of the same campaign."""

    __tablename__ = "publication_audience"
    __table_args__ = (
        ForeignKeyConstraint(
            ["campaign_id", "publication_id"],
            ["publication.campaign_id", "publication.id"],
            ondelete="CASCADE",
        ),
        ForeignKeyConstraint(
            ["campaign_id", "membership_id"], ["membership.campaign_id", "membership.id"]
        ),
    )

    publication_id: Mapped[uuid.UUID] = mapped_column(primary_key=True)
    membership_id: Mapped[uuid.UUID] = mapped_column(primary_key=True, index=True)
    campaign_id: Mapped[uuid.UUID] = mapped_column()
