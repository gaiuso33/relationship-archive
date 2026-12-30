"""The ExportTicket model: permission to download one export once (ADR-005, decision 2)."""

import uuid
from datetime import datetime

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    ForeignKeyConstraint,
    Index,
    LargeBinary,
    Text,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base


class ExportTicket(Base):
    __tablename__ = "export_tickets"
    __table_args__ = (
        # A ticket cannot belong to a different owner than its person, and deleting the person
        # deletes it.
        ForeignKeyConstraint(
            ["person_id", "owner_id"],
            ["people.id", "people.owner_id"],
            name="fk_export_tickets_person_id_owner_id_people",
            ondelete="CASCADE",
        ),
        CheckConstraint("octet_length(token_hash) = 32", name="token_hash_is_sha256"),
        # The full archive (stage 2) will need a migration to be allowed here.
        CheckConstraint("scope = 'person'", name="scope_allowed"),
        CheckConstraint("expires_at > created_at", name="expires_after_creation"),
        Index("ix_export_tickets_owner_id_person_id", "owner_id", "person_id"),
    )

    # SHA-256 of the ticket. The ticket itself is never stored.
    token_hash: Mapped[bytes] = mapped_column(LargeBinary, primary_key=True)
    # The verified Supabase user id. Never exposed or logged.
    owner_id: Mapped[uuid.UUID]
    scope: Mapped[str] = mapped_column(Text)
    person_id: Mapped[uuid.UUID]
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    consumed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
