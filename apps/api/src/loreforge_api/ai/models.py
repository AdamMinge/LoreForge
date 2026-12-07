"""Persisted AI jobs (04-ai "Execution and transparency"). GM-private."""

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import Boolean, CheckConstraint, DateTime, ForeignKey, Index, String, Text, func
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from loreforge_api.db import Base, created_at_column, id_column


class AiJob(Base):
    """One extraction run: inputs, provenance and the *validated* result only. The raw
    model text is never stored; the notes are kept to re-check evidence spans."""

    __tablename__ = "ai_job"
    __table_args__ = (
        CheckConstraint("kind IN ('debrief_extraction')", name="kind"),
        CheckConstraint(
            "status IN ('queued', 'running', 'succeeded', 'failed', 'cancelled')", name="status"
        ),
        Index("ix_ai_job_campaign_id_created_at", "campaign_id", "created_at"),
        # The worker's claim: runnable queued jobs and running jobs whose lease expired.
        Index("ix_ai_job_status_available_at", "status", "available_at"),
    )

    id: Mapped[uuid.UUID] = id_column()
    campaign_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("campaign.id"))
    created_by: Mapped[uuid.UUID] = mapped_column(ForeignKey("account.id"))
    operation_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("operation.id"))
    kind: Mapped[str] = mapped_column(String(32))
    status: Mapped[str] = mapped_column(String(16))
    schema_version: Mapped[str] = mapped_column(String(32))
    prompt_version: Mapped[str] = mapped_column(String(32))
    provider: Mapped[str] = mapped_column(String(32))
    model: Mapped[str | None] = mapped_column(String(64))
    attempts: Mapped[int] = mapped_column(default=0, server_default="0")
    notes: Mapped[str] = mapped_column(Text)
    notes_sha256: Mapped[str] = mapped_column(String(64))
    include_gm_secrets: Mapped[bool] = mapped_column()
    context_refs: Mapped[list[dict[str, Any]]] = mapped_column(JSONB)
    usage: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    result: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    error_code: Mapped[str | None] = mapped_column(String(40))
    created_at: Mapped[datetime] = created_at_column()
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # Worker lease (P0-07, ADR-0010): only the lease owner may record an outcome.
    lease_owner: Mapped[str | None] = mapped_column(String(100))
    lease_expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    run_count: Mapped[int] = mapped_column(default=0, server_default="0")
    available_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    cancel_requested: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false")
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
