"""Writes audit records (ADR-005, decision 1; docs/audit-records.md).

This is the only module that writes `AuditRecord`. It takes an event from a fixed list and has
no parameter for text or arbitrary data, so personal content cannot be recorded by accident.
"""

import uuid
from enum import Enum

from sqlalchemy import insert
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.core.errors import AppError, ErrorCode, log_error
from app.models.audit_event import AuditRecord


class AuditEvent(Enum):
    """Every event that may be recorded, as (event_type, outcome). The database checks it too."""

    PERSON_EXPORT_ISSUED = ("export.person", "issued")
    PERSON_EXPORT_DOWNLOADED = ("export.person", "downloaded")
    PERSON_EXPORT_REFUSED = ("export.person", "refused")
    ARCHIVE_EXPORT_ISSUED = ("export.archive", "issued")
    ARCHIVE_EXPORT_DOWNLOADED = ("export.archive", "downloaded")
    ARCHIVE_EXPORT_REFUSED = ("export.archive", "refused")
    PERSON_DELETION_STARTED = ("person.deletion", "started")
    PERSON_DELETION_COMPLETED = ("person.deletion", "completed")
    PERSON_DELETION_FAILED = ("person.deletion", "failed")
    REAUTHENTICATION_ACCEPTED = ("reauthentication", "accepted")
    REAUTHENTICATION_REFUSED = ("reauthentication", "refused")


def record_event(
    session: Session,
    owner_id: uuid.UUID,
    event: AuditEvent,
    *,
    person_id: uuid.UUID | None = None,
) -> None:
    """Write one record in the session's current transaction. **It does not commit.**

    The caller commits it on its own (a `started` record, before the action) or together with
    the action (a `completed` record).

    If the record cannot be written, this raises the standard 503 whatever the database error
    was. The transaction is left failed on purpose, not rolled back here: PostgreSQL then
    refuses to save anything else in it, even if a caller ignores the error.
    """
    event_type, outcome = AuditEvent(event).value
    statement = insert(AuditRecord).values(
        owner_id=owner_id, event_type=event_type, outcome=outcome, person_id=person_id
    )
    try:
        # Without autoflush, a problem with the caller's own pending changes is reported as
        # what it is, not as an audit failure.
        with session.no_autoflush:
            session.execute(statement)
    except SQLAlchemyError as error:
        log_error("audit_write_failed", error)
        raise AppError(ErrorCode.SERVICE_UNAVAILABLE) from None
