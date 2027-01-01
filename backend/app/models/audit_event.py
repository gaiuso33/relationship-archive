"""The AuditRecord model: one audited event in one user's archive (ADR-005, decision 1).

There is deliberately no free-text column, so a name, note or search text cannot be stored.
"""

import uuid
from datetime import datetime

from sqlalchemy import CheckConstraint, DateTime, Index, Text, func
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base


class AuditRecord(Base):
    __tablename__ = "audit_events"
    __table_args__ = (
        # A new event needs a migration as well as an entry in `AuditEvent`.
        CheckConstraint(
            "(event_type IN ('export.person', 'export.archive') "
            "AND outcome IN ('issued', 'downloaded', 'refused')) "
            "OR (event_type = 'person.deletion' "
            "AND outcome IN ('started', 'completed', 'failed')) "
            "OR (event_type = 'reauthentication' AND outcome IN ('accepted', 'refused'))",
            name="event_allowed",
        ),
        # A refused export may lack a person, because its ticket may be unknown.
        CheckConstraint(
            "person_id IS NOT NULL OR (event_type = 'export.person' AND outcome = 'refused') "
            "OR event_type IN ('export.archive', 'reauthentication')",
            name="person_id_required",
        ),
        # A full export and re-authentication concern no single person.
        CheckConstraint(
            "person_id IS NULL OR event_type NOT IN ('export.archive', 'reauthentication')",
            name="person_id_not_allowed",
        ),
        Index("ix_audit_events_owner_id_occurred_at", "owner_id", "occurred_at"),
        # The migration also adds a trigger that refuses every UPDATE. SQLAlchemy models and
        # `alembic check` do not cover triggers; tests/test_audit_events.py does.
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    # The verified Supabase user id. Never exposed or logged.
    owner_id: Mapped[uuid.UUID]
    # The real time of the write; now() would be the start of the transaction.
    occurred_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.clock_timestamp()
    )
    event_type: Mapped[str] = mapped_column(Text)
    outcome: Mapped[str] = mapped_column(Text)
    # No foreign key: the record of a deletion must outlive the person it refers to.
    person_id: Mapped[uuid.UUID | None]
