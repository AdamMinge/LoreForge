"""Append-only audit trail for shared and security-relevant writes.

The database rejects UPDATE, DELETE and TRUNCATE on ``audit_event`` (trigger in
migration 0002). Never store tokens, passwords, e-mail addresses or private text
in ``details``; identifiers and coarse outcomes only.
"""

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import BigInteger, Identity, String
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, Session, mapped_column

from loreforge_api.db import Base, created_at_column


class AuditEvent(Base):
    __tablename__ = "audit_event"

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    occurred_at: Mapped[datetime] = created_at_column()
    actor_account_id: Mapped[uuid.UUID | None] = mapped_column(index=True)
    action: Mapped[str] = mapped_column(String(64))
    workspace_id: Mapped[uuid.UUID | None] = mapped_column()
    campaign_id: Mapped[uuid.UUID | None] = mapped_column(index=True)
    target_type: Mapped[str | None] = mapped_column(String(64))
    target_id: Mapped[uuid.UUID | None] = mapped_column()
    request_id: Mapped[str | None] = mapped_column(String(64))
    details: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict, server_default="{}")


def record(
    db: Session,
    action: str,
    *,
    actor_account_id: uuid.UUID | None,
    request_id: str | None = None,
    workspace_id: uuid.UUID | None = None,
    campaign_id: uuid.UUID | None = None,
    target_type: str | None = None,
    target_id: uuid.UUID | None = None,
    details: dict[str, Any] | None = None,
) -> None:
    """Add an audit event to the caller's transaction (committed or rolled back with it)."""
    db.add(
        AuditEvent(
            action=action,
            actor_account_id=actor_account_id,
            request_id=request_id,
            workspace_id=workspace_id,
            campaign_id=campaign_id,
            target_type=target_type,
            target_id=target_id,
            details=details or {},
        )
    )
