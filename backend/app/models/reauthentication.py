"""The Reauthentication model: permission for one sensitive action (ADR-005, decision 4)."""

import uuid
from datetime import datetime

from sqlalchemy import CheckConstraint, DateTime, Text
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base


class Reauthentication(Base):
    __tablename__ = "reauthentications"
    __table_args__ = (
        # Account deletion will need a migration to be allowed here.
        CheckConstraint("purpose = 'archive_export'", name="purpose_allowed"),
        CheckConstraint("expires_at > created_at", name="expires_after_creation"),
    )

    # The Supabase session of the new sign-in. As the primary key it can be accepted only once.
    # Never exposed or logged.
    session_id: Mapped[uuid.UUID] = mapped_column(primary_key=True)
    # The verified Supabase user id. Never exposed or logged.
    owner_id: Mapped[uuid.UUID] = mapped_column(index=True)
    purpose: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    # A used row stays until it expires, so that its sign-in cannot be accepted again.
    consumed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
