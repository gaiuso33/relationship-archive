"""Data access for people. Every function takes the owner and applies it in SQL.

This is the only module that queries `Person`. There is deliberately no function that reads,
changes or deletes a person by id alone: the owner is a required argument of every one, and
every statement carries `Person.owner_id == owner_id`. A person who belongs to someone else is
therefore indistinguishable from one that does not exist (the caller sees `None`), so
an identifier from another user can neither be used nor confirmed to exist.
"""

import uuid
from collections.abc import Sequence

from sqlalchemy import delete, func, select, update
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.core.errors import AppError, log_error
from app.models.person import Person
from app.schemas.people import PersonCreate
from app.services import notes as notes_service
from app.services.audit import AuditEvent, record_event


def list_people(session: Session, owner_id: uuid.UUID) -> Sequence[Person]:
    statement = (
        select(Person)
        .where(Person.owner_id == owner_id)
        .order_by(func.lower(Person.display_name), Person.id)
    )
    return session.scalars(statement).all()


def search_people(session: Session, owner_id: uuid.UUID, query: str) -> Sequence[Person]:
    """The owner's people whose name contains `query`, in the same order as `list_people`.

    Names only: notes, interests and preferences are never searched (product requirements,
    section 5.2). `query` is a bound parameter, never part of the SQL text, and is escaped
    (`autoescape`) so that `%`, `_` and `/` in it match themselves instead of acting as LIKE
    wildcards or the escape character. The statement is `name ILIKE '%' || :query || '%'
    ESCAPE '/'`, so a backslash is an ordinary character.

    Case-insensitivity is PostgreSQL's `ILIKE`, which follows the database's character-class
    settings (`LC_CTYPE`, or the ICU locale). In a `C` database only ASCII letters fold; in
    others most scripts fold, with differences for some letters (docs/people-api.md). There is
    no accent folding and no Unicode normalisation. The owner filter is in the same statement.
    """
    statement = (
        select(Person)
        .where(Person.owner_id == owner_id, Person.display_name.icontains(query, autoescape=True))
        .order_by(func.lower(Person.display_name), Person.id)
    )
    return session.scalars(statement).all()


def get_person(session: Session, owner_id: uuid.UUID, person_id: uuid.UUID) -> Person | None:
    statement = select(Person).where(Person.id == person_id, Person.owner_id == owner_id)
    return session.scalars(statement).one_or_none()


def create_person(session: Session, owner_id: uuid.UUID, data: PersonCreate) -> Person:
    person = Person(owner_id=owner_id, **data.model_dump())
    session.add(person)
    session.commit()
    session.refresh(person)
    return person


def update_person(
    session: Session, owner_id: uuid.UUID, person_id: uuid.UUID, changes: dict[str, object]
) -> Person | None:
    """Apply `changes` to the owner's person, in one statement that includes the ownership test."""
    statement = (
        update(Person)
        .where(Person.id == person_id, Person.owner_id == owner_id)
        .values(**changes, updated_at=func.now())
        .returning(Person)
        .execution_options(populate_existing=True)
    )
    person = session.scalars(statement).one_or_none()
    session.commit()
    return person


def delete_person(session: Session, owner_id: uuid.UUID, person_id: uuid.UUID) -> int | None:
    """Delete the owner's person and their notes, with audit records (ADR-005, decision 1).

    Returns how many notes were deleted, or None if the person is not theirs. `started` is
    committed before anything is deleted; `completed` is committed together with the deletion.
    """
    owned = select(Person.id).where(Person.id == person_id, Person.owner_id == owner_id)
    if session.scalar(owned) is None:
        return None
    record_event(session, owner_id, AuditEvent.PERSON_DELETION_STARTED, person_id=person_id)
    session.commit()

    try:
        # Locking the person makes a note that is being added wait, so none escapes the count.
        found = session.scalar(owned.with_for_update()) is not None
        if found:
            # Deleted here, not left to the foreign key's cascade, because this gives the exact
            # number even if a note is deleted at the same moment.
            notes_deleted = notes_service.delete_all_notes(session, owner_id, person_id)
            session.execute(
                delete(Person).where(Person.id == person_id, Person.owner_id == owner_id)
            )
            record_event(
                session, owner_id, AuditEvent.PERSON_DELETION_COMPLETED, person_id=person_id
            )
    except Exception:
        _record_failed_deletion(session, owner_id, person_id)
        raise
    if not found:
        # Another request deleted the person first, so this one deleted nothing.
        _record_failed_deletion(session, owner_id, person_id)
        return None
    # Outside the `try`: if the connection is lost while committing, the deletion may or may not
    # have happened, so it must not be recorded as failed.
    session.commit()
    return notes_deleted


def _record_failed_deletion(session: Session, owner_id: uuid.UUID, person_id: uuid.UUID) -> None:
    """Undo the deletion and record `failed`, as a best effort: `started` is already saved."""
    try:
        session.rollback()
        record_event(session, owner_id, AuditEvent.PERSON_DELETION_FAILED, person_id=person_id)
        session.commit()
    except AppError:
        pass  # `record_event` has logged it.
    except SQLAlchemyError as error:
        log_error("audit_write_failed", error)
