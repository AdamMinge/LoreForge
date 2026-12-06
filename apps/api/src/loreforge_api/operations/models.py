"""Durable operation records: one row per applied mutation, keyed for idempotent replay."""

import uuid
from datetime import datetime

from sqlalchemy import ForeignKey, LargeBinary, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from loreforge_api.db import Base, created_at_column, id_column


class Operation(Base):
    """Committed in the same transaction as the mutation it records (or not at all).

    Stores the request digest and a *reference* to the result, never a response body:
    replays re-project the current state under current authorization.
    """

    __tablename__ = "operation"
    __table_args__ = (UniqueConstraint("actor_account_id", "scope", "operation_id"),)

    id: Mapped[uuid.UUID] = id_column()
    operation_id: Mapped[uuid.UUID] = mapped_column()  # client-chosen key
    actor_account_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("account.id"))
    scope: Mapped[str] = mapped_column(String(80))  # e.g. "campaign:<uuid>"
    request_digest: Mapped[bytes] = mapped_column(LargeBinary(32))
    result_type: Mapped[str | None] = mapped_column(String(32))
    result_id: Mapped[uuid.UUID | None] = mapped_column()
    http_status: Mapped[int | None] = mapped_column()
    created_at: Mapped[datetime] = created_at_column()
