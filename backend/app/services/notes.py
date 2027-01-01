"""Data access for notes. Every function takes the owner and the person, and applies both in SQL.

The one exception is `stream_archive`, which reads all of one owner's people and notes.

This is the only module that queries `Note`. There is no function that reads, changes or
deletes a note by its id alone: the owner and the parent person are required arguments of
every one, and every statement carries `owner_id` and `person_id` conditions. Something that
belongs to another user (or to another of the caller's people) is therefore indistinguishable
from something that does not exist: the caller sees `None` or `False`.

The composite foreign key (person_id, owner_id) on `notes` is a backstop that makes a note
with a different owner than its person impossible even if this module had a defect. It is not
the authorization mechanism: `create_note` checks the person's owner in the same statement.
"""

import uuid
from collections.abc import Generator, Sequence
from typing import Any

from sqlalchemy import (
    Row,
    Text,
    Uuid,
    delete,
    func,
    insert,
    literal,
    select,
    true,
    union_all,
    update,
)
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.models.note import Note
from app.models.person import Person

_FOREIGN_KEY_VIOLATION = "23503"
_ROWS_AT_A_TIME = 200


def _owns_person(session: Session, owner_id: uuid.UUID, person_id: uuid.UUID) -> bool:
    statement = select(Person.id).where(Person.id == person_id, Person.owner_id == owner_id)
    return session.scalar(statement) is not None


def list_notes(
    session: Session, owner_id: uuid.UUID, person_id: uuid.UUID, *, limit: int, offset: int
) -> Sequence[Note] | None:
    """The owner's notes for one person, newest first, or None if the person is not theirs."""
    if not _owns_person(session, owner_id, person_id):
        return None
    statement = (
        select(Note)
        .where(Note.owner_id == owner_id, Note.person_id == person_id)
        .order_by(Note.created_at.desc(), Note.id.desc())
        .limit(limit)
        .offset(offset)
    )
    return session.scalars(statement).all()


def list_all_notes(session: Session, owner_id: uuid.UUID, person_id: uuid.UUID) -> Sequence[Note]:
    """Every note about the owner's person, newest first, for an export."""
    statement = (
        select(Note)
        .where(Note.owner_id == owner_id, Note.person_id == person_id)
        .order_by(Note.created_at.desc(), Note.id.desc())
    )
    return session.scalars(statement).all()


def stream_archive(session: Session, owner_id: uuid.UUID) -> Generator[Row[Any]]:
    """Everything the owner has saved, a few rows at a time, for the export of the archive.

    Each person is one row with `note_id` empty, followed by one row for each of their notes.
    People are ordered as in `list_people`, and notes as in `list_all_notes`.

    It is one statement on purpose: PostgreSQL shows a statement the data as it was at one
    moment, so a change made while the rows are being read is either all there or not at all.

    The caller must close it (`contextlib.closing`), because it holds a database cursor.
    """
    people = select(
        Person.id.label("person_id"),
        literal(None, Uuid()).label("note_id"),
        Person.display_name,
        Person.birthday,
        Person.timezone,
        Person.interests,
        Person.preferences,
        literal(None, Text()).label("content"),
        Person.created_at,
        Person.updated_at,
    ).where(Person.owner_id == owner_id)
    notes = select(
        Note.person_id,
        Note.id,
        # Not repeated for every note: a person's fields can be longer than the note.
        literal(None, Person.display_name.type),
        literal(None, Person.birthday.type),
        literal(None, Person.timezone.type),
        literal(None, Person.interests.type),
        literal(None, Person.preferences.type),
        Note.content,
        Note.created_at,
        Note.updated_at,
    ).where(Note.owner_id == owner_id)
    rows = union_all(people, notes).subquery()
    # Gives the notes their person's name to be sorted by. Joining the two tables instead can take
    # minutes: with outdated statistics, PostgreSQL may compare every note with every person.
    name = func.max(func.lower(rows.c.display_name)).over(partition_by=rows.c.person_id)
    statement = select(rows).order_by(
        name,
        rows.c.person_id,
        rows.c.note_id.is_not(None),
        rows.c.created_at.desc(),
        rows.c.note_id.desc(),
    )
    with session.execute(statement, execution_options={"yield_per": _ROWS_AT_A_TIME}) as result:
        yield from result


def create_note(
    session: Session, owner_id: uuid.UUID, person_id: uuid.UUID, content: str
) -> Note | None:
    """Add a note to the owner's person, or return None if the person is not theirs.

    One INSERT ... SELECT: the row is produced only if a person with this id and this owner
    exists, so the ownership test and the write cannot be separated.
    """
    # One reading of the clock for both columns, so a new note has created_at == updated_at
    # (clients can tell an edited note by updated_at > created_at). Reading the clock twice
    # would give two slightly different values.
    written_at = select(func.clock_timestamp().label("written_at")).subquery()
    owned_person = (
        select(
            literal(uuid.uuid4(), Uuid()),
            Person.owner_id,
            Person.id,
            literal(content, Text()),
            written_at.c.written_at,
            written_at.c.written_at,
        )
        .select_from(Person)
        .join(written_at, true())
        .where(Person.id == person_id, Person.owner_id == owner_id)
    )
    statement = (
        insert(Note)
        .from_select(
            ["id", "owner_id", "person_id", "content", "created_at", "updated_at"], owned_person
        )
        .returning(Note)
    )
    try:
        note = session.scalars(statement).one_or_none()
        session.commit()
    except IntegrityError as error:
        # The person was deleted after the ownership test saw it but before the row was
        # checked. It is the same situation as a person that does not exist.
        if getattr(error.orig, "sqlstate", None) != _FOREIGN_KEY_VIOLATION:
            raise
        session.rollback()
        return None
    return note


def update_note(
    session: Session,
    owner_id: uuid.UUID,
    person_id: uuid.UUID,
    note_id: uuid.UUID,
    content: str,
) -> Note | None:
    """Replace the text of the owner's note, in one statement that includes every test."""
    statement = (
        update(Note)
        .where(Note.id == note_id, Note.person_id == person_id, Note.owner_id == owner_id)
        .values(content=content, updated_at=func.clock_timestamp())
        .returning(Note)
        .execution_options(populate_existing=True)
    )
    note = session.scalars(statement).one_or_none()
    session.commit()
    return note


def delete_all_notes(session: Session, owner_id: uuid.UUID, person_id: uuid.UUID) -> int:
    """Delete every note about the owner's person and return how many. **Does not commit.**

    It is one step of deleting a person (`people.delete_person`), which commits it.
    """
    statement = delete(Note).where(Note.person_id == person_id, Note.owner_id == owner_id)
    return session.execute(statement).rowcount


def delete_note(
    session: Session, owner_id: uuid.UUID, person_id: uuid.UUID, note_id: uuid.UUID
) -> bool:
    statement = delete(Note).where(
        Note.id == note_id, Note.person_id == person_id, Note.owner_id == owner_id
    )
    deleted = session.execute(statement).rowcount > 0
    session.commit()
    return deleted
