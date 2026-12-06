"""Private binary assets. Bytes live in private storage keyed by ``id``; never statically served."""

import uuid
from datetime import datetime

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    ForeignKey,
    LargeBinary,
    String,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column

from loreforge_api.db import Base, created_at_column, id_column

ALLOWED_MEDIA_TYPES = ("image/png", "image/jpeg", "image/webp")


class Asset(Base):
    __tablename__ = "asset"
    __table_args__ = (
        UniqueConstraint("campaign_id", "id"),
        CheckConstraint(
            "media_type IN ('image/png', 'image/jpeg', 'image/webp')", name="media_type"
        ),
        CheckConstraint("byte_size > 0", name="byte_size"),
    )

    id: Mapped[uuid.UUID] = id_column()
    campaign_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("campaign.id"), index=True)
    label: Mapped[str] = mapped_column(String(200))
    media_type: Mapped[str] = mapped_column(String(32))
    byte_size: Mapped[int] = mapped_column(BigInteger)
    sha256: Mapped[bytes] = mapped_column(LargeBinary(32))
    width: Mapped[int] = mapped_column()
    height: Mapped[int] = mapped_column()
    created_by: Mapped[uuid.UUID] = mapped_column(ForeignKey("account.id"))
    created_at: Mapped[datetime] = created_at_column()
