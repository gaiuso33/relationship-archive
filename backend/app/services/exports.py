"""Exports of one person, delivered with a single-use ticket (ADR-005, decisions 1 and 2).

This is the only module that queries `ExportTicket`. Every statement carries the owner. Neither
the ticket nor the exported content is ever stored or logged.
"""

import hashlib
import secrets
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from sqlalchemy import LargeBinary, Text, delete, func, insert, literal, or_, select, true, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.models.export_ticket import ExportTicket
from app.models.person import Person
from app.schemas.exports import ExportedNote, ExportedPerson, ExportFile
from app.services import notes as notes_service
from app.services import people as people_service
from app.services.audit import AuditEvent, record_event

TICKET_LIFETIME = timedelta(minutes=2)
_SCOPE = "person"
_FOREIGN_KEY_VIOLATION = "23503"


@dataclass(frozen=True)
class IssuedTicket:
    ticket: str
    expires_at: datetime


@dataclass(frozen=True)
class Download:
    filename: str
    content: bytes


def _hash(ticket: str) -> bytes:
    # The ticket is 256 random bits, so a plain hash cannot be reversed by guessing.
    return hashlib.sha256(ticket.encode()).digest()


def issue_person_ticket(
    session: Session, owner_id: uuid.UUID, person_id: uuid.UUID
) -> IssuedTicket | None:
    """Create a ticket to export the owner's person, or return None if the person is not theirs."""
    ticket = secrets.token_urlsafe(32)
    # One reading of the database's clock, so the lifetime is exact.
    clock = select(func.clock_timestamp().label("now")).subquery()
    owned_person = (
        select(
            literal(_hash(ticket), LargeBinary()),
            Person.owner_id,
            literal(_SCOPE, Text()),
            Person.id,
            clock.c.now,
            clock.c.now + TICKET_LIFETIME,
        )
        .select_from(Person)
        .join(clock, true())
        .where(Person.id == person_id, Person.owner_id == owner_id)
    )
    statement = (
        insert(ExportTicket)
        .from_select(
            ["token_hash", "owner_id", "scope", "person_id", "created_at", "expires_at"],
            owned_person,
        )
        .returning(ExportTicket.expires_at)
    )
    try:
        expires_at = session.scalar(statement)
    except IntegrityError as error:
        # The person was deleted while the ticket was being created.
        if getattr(error.orig, "sqlstate", None) != _FOREIGN_KEY_VIOLATION:
            raise
        session.rollback()
        return None
    if expires_at is None:
        return None
    # After the insert, never before it: the insert may wait for a deletion of the person, and that
    # deletion must not be waiting for tickets locked here.
    _remove_finished_tickets(session, owner_id)
    record_event(session, owner_id, AuditEvent.PERSON_EXPORT_ISSUED, person_id=person_id)
    session.commit()
    return IssuedTicket(ticket=ticket, expires_at=expires_at)


def _remove_finished_tickets(session: Session, owner_id: uuid.UUID) -> None:
    """Delete the owner's used and expired tickets. Skips any that another request is using."""
    finished = (
        select(ExportTicket.token_hash)
        .where(
            ExportTicket.owner_id == owner_id,
            or_(
                ExportTicket.consumed_at.is_not(None),
                ExportTicket.expires_at <= func.clock_timestamp(),
            ),
        )
        .with_for_update(skip_locked=True)
    )
    session.execute(
        delete(ExportTicket)
        .where(ExportTicket.owner_id == owner_id, ExportTicket.token_hash.in_(finished))
        .execution_options(synchronize_session=False)
    )


def redeem_person_ticket(session: Session, owner_id: uuid.UUID, ticket: str) -> Download | None:
    """Use a ticket and build its file, or record a refusal and return None.

    One statement tests the ticket and marks it used, so it cannot be used twice. The file is
    complete before the commit: if anything fails, the ticket stays unused.
    """
    statement = (
        update(ExportTicket)
        .where(
            ExportTicket.token_hash == _hash(ticket),
            ExportTicket.owner_id == owner_id,
            ExportTicket.scope == _SCOPE,
            ExportTicket.consumed_at.is_(None),
            ExportTicket.expires_at > func.clock_timestamp(),
        )
        .values(consumed_at=func.clock_timestamp())
        .returning(ExportTicket.person_id)
        .execution_options(synchronize_session=False)
    )
    person_id = session.scalar(statement)
    if person_id is None:
        # Without the person, even for a known ticket: the reason is not looked up.
        record_event(session, owner_id, AuditEvent.PERSON_EXPORT_REFUSED)
        session.commit()
        return None
    download = _build_person_file(session, owner_id, person_id)
    record_event(session, owner_id, AuditEvent.PERSON_EXPORT_DOWNLOADED, person_id=person_id)
    session.commit()
    return download


def _build_person_file(session: Session, owner_id: uuid.UUID, person_id: uuid.UUID) -> Download:
    person = people_service.get_person(session, owner_id, person_id)
    if person is None:
        # Cannot happen: deleting the person has to wait for the ticket this request has locked.
        raise RuntimeError("the person of a valid export ticket is missing")
    notes = notes_service.list_all_notes(session, owner_id, person_id)
    exported_at = datetime.now(UTC)
    file = ExportFile(
        scope=_SCOPE,
        exported_at=exported_at,
        people=[
            ExportedPerson(
                display_name=person.display_name,
                birthday=person.birthday,
                timezone=person.timezone,
                interests=person.interests,
                preferences=person.preferences,
                created_at=person.created_at,
                updated_at=person.updated_at,
                notes=[ExportedNote.model_validate(note) for note in notes],
            )
        ],
    )
    return Download(
        # Never the person's name: file names end up in download histories and backups.
        filename=f"relationship-archive-export-{exported_at:%Y-%m-%d}.json",
        content=file.model_dump_json(indent=2).encode(),
    )
