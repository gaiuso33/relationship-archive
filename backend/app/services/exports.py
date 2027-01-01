"""Exports, delivered with a single-use ticket (ADR-005, decisions 1 and 2).

One person, or the whole archive. The whole archive also needs a permission from
`reauthentication` and has a size limit.

This is the only module that queries `ExportTicket`. Every statement carries the owner. Neither
the ticket nor the exported content is ever stored or logged.
"""

import hashlib
import io
import secrets
import uuid
from collections.abc import Iterable, Iterator
from contextlib import closing
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from itertools import groupby
from typing import Any

from pydantic import BaseModel
from sqlalchemy import (
    LargeBinary,
    Row,
    Text,
    Uuid,
    delete,
    func,
    insert,
    literal,
    or_,
    select,
    update,
)
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.errors import AppError, ErrorCode
from app.models.export_ticket import ExportTicket
from app.models.person import Person
from app.schemas.exports import ExportedNote, ExportedPerson, ExportFile
from app.schemas.reauthentication import Purpose
from app.services import notes as notes_service
from app.services import people as people_service
from app.services.audit import AuditEvent, record_event
from app.services.reauthentication import use_permission

TICKET_LIFETIME = timedelta(minutes=2)
# The file is complete in memory before it is sent, so its size must have a limit (issue #112).
MAX_ARCHIVE_BYTES = 50_000_000
_PERSON = "person"
_ARCHIVE = "archive"
_FOREIGN_KEY_VIOLATION = "23503"


@dataclass(frozen=True)
class IssuedTicket:
    ticket: str
    expires_at: datetime


@dataclass(frozen=True)
class Download:
    filename: str
    content: bytes


# --- asking ----------------------------------------------------------------------------------


def issue_person_ticket(
    session: Session, owner_id: uuid.UUID, person_id: uuid.UUID
) -> IssuedTicket | None:
    """Create a ticket to export the owner's person, or return None if the person is not theirs."""
    try:
        issued = _create_ticket(session, owner_id, person_id)
    except IntegrityError as error:
        # The person was deleted while the ticket was being created.
        if getattr(error.orig, "sqlstate", None) != _FOREIGN_KEY_VIOLATION:
            raise
        session.rollback()
        return None
    if issued is None:
        return None
    # After the insert, never before it: the insert may wait for a deletion of the person, and that
    # deletion must not be waiting for tickets locked here.
    _remove_finished_tickets(session, owner_id)
    record_event(session, owner_id, AuditEvent.PERSON_EXPORT_ISSUED, person_id=person_id)
    session.commit()
    return issued


def issue_archive_ticket(session: Session, owner_id: uuid.UUID) -> IssuedTicket:
    """Use up a permission and create a ticket to export everything the owner has.

    Raises 403 if there is no permission, and 413 if the archive is too large. Both are recorded.
    The permission is used only if the ticket is created: they are committed together.
    """
    if not use_permission(session, owner_id, Purpose.ARCHIVE_EXPORT):
        raise _refuse_archive(session, owner_id, ErrorCode.FORBIDDEN)
    # After the permission, so that only someone who has one can make the server read everything.
    if not _write_archive(session, owner_id, datetime.now(UTC), None):
        raise _refuse_archive(session, owner_id, ErrorCode.TOO_LARGE)
    issued = _create_ticket(session, owner_id, None)
    if issued is None:
        raise RuntimeError("a ticket for the archive does not depend on any row")
    _remove_finished_tickets(session, owner_id)
    record_event(session, owner_id, AuditEvent.ARCHIVE_EXPORT_ISSUED)
    session.commit()
    return issued


def _refuse_archive(session: Session, owner_id: uuid.UUID, code: ErrorCode) -> AppError:
    """Undo what this request did, record the refusal, and return the error to raise."""
    session.rollback()
    record_event(session, owner_id, AuditEvent.ARCHIVE_EXPORT_REFUSED)
    session.commit()
    return AppError(code)


# --- tickets ---------------------------------------------------------------------------------


def _hash(ticket: str) -> bytes:
    # The ticket is 256 random bits, so a plain hash cannot be reversed by guessing.
    return hashlib.sha256(ticket.encode()).digest()


def _create_ticket(
    session: Session, owner_id: uuid.UUID, person_id: uuid.UUID | None
) -> IssuedTicket | None:
    """Save a new ticket for one person, or for the archive if `person_id` is None.

    Returns None if the person is not the owner's. Does not commit.
    """
    ticket = secrets.token_urlsafe(32)
    # One reading of the database's clock, so the lifetime is exact.
    clock = select(func.clock_timestamp().label("now")).subquery()
    values = select(
        literal(_hash(ticket), LargeBinary()),
        literal(owner_id, Uuid()),
        literal(_ARCHIVE if person_id is None else _PERSON, Text()),
        literal(person_id, Uuid()),
        clock.c.now,
        clock.c.now + TICKET_LIFETIME,
    )
    if person_id is not None:
        owned = select(Person.id).where(Person.id == person_id, Person.owner_id == owner_id)
        values = values.where(owned.exists())
    statement = (
        insert(ExportTicket)
        .from_select(
            ["token_hash", "owner_id", "scope", "person_id", "created_at", "expires_at"], values
        )
        .returning(ExportTicket.expires_at)
    )
    expires_at = session.scalar(statement)
    return None if expires_at is None else IssuedTicket(ticket=ticket, expires_at=expires_at)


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


def _use_ticket(
    session: Session, owner_id: uuid.UUID, scope: str, ticket: str
) -> Row[tuple[uuid.UUID | None]] | None:
    """Mark a ticket used and return its person, or return None if it cannot be used.

    One statement tests the ticket and marks it, so it cannot be used twice. Does not commit.
    """
    statement = (
        update(ExportTicket)
        .where(
            ExportTicket.token_hash == _hash(ticket),
            ExportTicket.owner_id == owner_id,
            ExportTicket.scope == scope,
            ExportTicket.consumed_at.is_(None),
            ExportTicket.expires_at > func.clock_timestamp(),
        )
        .values(consumed_at=func.clock_timestamp())
        .returning(ExportTicket.person_id)
        .execution_options(synchronize_session=False)
    )
    return session.execute(statement).one_or_none()


# --- downloading -----------------------------------------------------------------------------


def redeem_person_ticket(session: Session, owner_id: uuid.UUID, ticket: str) -> Download | None:
    """Use a ticket and build its file, or record a refusal and return None.

    The file is complete before the commit: if anything fails, the ticket stays unused.
    """
    used = _use_ticket(session, owner_id, _PERSON, ticket)
    if used is None or used.person_id is None:
        # Without the person, even for a known ticket: the reason is not looked up.
        record_event(session, owner_id, AuditEvent.PERSON_EXPORT_REFUSED)
        session.commit()
        return None
    download = _build_person_file(session, owner_id, used.person_id)
    record_event(session, owner_id, AuditEvent.PERSON_EXPORT_DOWNLOADED, person_id=used.person_id)
    session.commit()
    return download


def redeem_archive_ticket(session: Session, owner_id: uuid.UUID, ticket: str) -> Download | None:
    """Like `redeem_person_ticket`, for everything the owner has.

    Raises 413, and leaves the ticket unused, if the archive has become too large since.
    """
    if _use_ticket(session, owner_id, _ARCHIVE, ticket) is None:
        record_event(session, owner_id, AuditEvent.ARCHIVE_EXPORT_REFUSED)
        session.commit()
        return None
    exported_at = datetime.now(UTC)
    file = io.BytesIO()
    if not _write_archive(session, owner_id, exported_at, file):
        raise _refuse_archive(session, owner_id, ErrorCode.TOO_LARGE)
    record_event(session, owner_id, AuditEvent.ARCHIVE_EXPORT_DOWNLOADED)
    session.commit()
    return Download(
        filename=f"relationship-archive-full-export-{exported_at:%Y-%m-%d}.json",
        content=file.getvalue(),
    )


def _build_person_file(session: Session, owner_id: uuid.UUID, person_id: uuid.UUID) -> Download:
    person = people_service.get_person(session, owner_id, person_id)
    if person is None:
        # Cannot happen: deleting the person has to wait for the ticket this request has locked.
        raise RuntimeError("the person of a valid export ticket is missing")
    notes = notes_service.list_all_notes(session, owner_id, person_id)
    exported_at = datetime.now(UTC)
    file = ExportFile(
        scope=_PERSON,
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


def _write_archive(
    session: Session, owner_id: uuid.UUID, exported_at: datetime, file: io.BytesIO | None
) -> bool:
    """Write the file of the whole archive, or only measure it if `file` is None.

    Returns False as soon as it is over the limit. Measuring runs the same code as writing, so
    the two cannot disagree about the size.
    """
    size = 0
    # Closed here, whatever happens. If it were left to Python after an error, the database cursor
    # could be closed later, while another request is using the same connection.
    with closing(notes_service.stream_archive(session, owner_id)) as rows:
        for piece in _archive_pieces(rows, exported_at):
            size += len(piece)
            if size > MAX_ARCHIVE_BYTES:
                return False
            if file is not None:
                file.write(piece)
    return True


def _archive_pieces(rows: Iterator[Row[Any]], exported_at: datetime) -> Iterator[bytes]:
    """The file of the whole archive in small pieces, so that it is never in memory as objects."""
    people = (_person_pieces(group) for _, group in groupby(rows, key=lambda row: row.person_id))
    return _with_items(ExportFile(scope=_ARCHIVE, exported_at=exported_at, people=[]), people)


def _person_pieces(rows: Iterator[Row[Any]]) -> Iterator[bytes]:
    """One person from `stream_archive`: their own row, then one for each note."""
    person = next(rows)
    exported = ExportedPerson(
        display_name=person.display_name,
        birthday=person.birthday,
        timezone=person.timezone,
        interests=person.interests,
        preferences=person.preferences,
        created_at=person.created_at,
        updated_at=person.updated_at,
        notes=[],
    )
    return _with_items(exported, ([_to_json(ExportedNote.model_validate(row))] for row in rows))


def _to_json(model: BaseModel) -> bytes:
    return model.model_dump_json(indent=2).encode()


def _with_items(model: BaseModel, items: Iterable[Iterable[bytes]]) -> Iterator[bytes]:
    """`model` as JSON, with `items` in its last field, which must be an empty list.

    Gives the same bytes as `model_dump_json(indent=2)` would with the items in the list.
    """
    text = _to_json(model)
    end = b"]\n}"
    if not text.endswith(b"[" + end):
        raise RuntimeError("the last field is not an empty list")
    yield text.removesuffix(end)
    indent = b"\n    "
    before = indent
    for item in items:
        yield before
        for piece in item:
            # Only the layout has line breaks: inside a JSON string they are written as `\\n`.
            yield piece.replace(b"\n", indent)
        before = b"," + indent
    if before != indent:
        yield b"\n  "
    yield end
