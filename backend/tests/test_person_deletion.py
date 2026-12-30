"""Deleting a person: the summary, and its audit records (issue #102, ADR-005 decisions 1 and 5).

These tests commit, because what is saved at each step is the point. Every test uses its own
synthetic owner, whose rows are removed afterwards.
"""

import io
import threading
import time
import uuid
from collections.abc import Callable, Iterator
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, delete, func, insert, select, text
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session

from app.core.errors import AppError, ErrorCode
from app.core.logging import configure_logging
from app.db.session import get_session
from app.main import API_V1_PREFIX, create_app
from app.models import AuditRecord, Note, Person
from app.services import notes as notes_service
from app.services import people as people_service
from app.services.audit import AuditEvent, record_event
from tests import auth_support as a

PEOPLE = f"{API_V1_PREFIX}/people"
SECRET = "SyntheticTextNeverLogThis"


@pytest.fixture
def owner(migrated_engine: Engine) -> Iterator[uuid.UUID]:
    owner_id = uuid.uuid4()
    yield owner_id
    remove_rows_of(migrated_engine, owner_id)


@pytest.fixture
def other_owner(migrated_engine: Engine) -> Iterator[uuid.UUID]:
    owner_id = uuid.uuid4()
    yield owner_id
    remove_rows_of(migrated_engine, owner_id)


def remove_rows_of(engine: Engine, owner_id: uuid.UUID) -> None:
    with Session(engine) as session:
        for model in (AuditRecord, Person):  # Notes go with their person.
            session.execute(delete(model).where(model.owner_id == owner_id))
        session.commit()


def add_person(engine: Engine, owner_id: uuid.UUID, notes: int = 0) -> uuid.UUID:
    person_id = uuid.uuid4()
    with Session(engine) as session:
        session.execute(insert(Person).values(id=person_id, owner_id=owner_id, display_name=SECRET))
        for _ in range(notes):
            session.execute(
                insert(Note).values(owner_id=owner_id, person_id=person_id, content=SECRET)
            )
        session.commit()
    return person_id


def count(engine: Engine, model: type[Person] | type[Note], owner_id: uuid.UUID) -> int:
    with Session(engine) as session:
        query = select(func.count()).select_from(model).where(model.owner_id == owner_id)
        return session.scalar(query) or 0


def outcomes(engine: Engine, owner_id: uuid.UUID, person_id: uuid.UUID) -> list[str]:
    """The saved outcomes, oldest first. Every record must be about this person's deletion."""
    query = (
        select(AuditRecord.event_type, AuditRecord.person_id, AuditRecord.outcome)
        .where(AuditRecord.owner_id == owner_id)
        .order_by(AuditRecord.occurred_at)
    )
    with Session(engine) as session:
        rows = session.execute(query).all()
    assert all(row[:2] == ("person.deletion", person_id) for row in rows)
    return [row.outcome for row in rows]


@pytest.fixture
def client(migrated_engine: Engine, log_format: str, log_stream: io.StringIO) -> TestClient:
    settings = a.auth_settings(log_level="DEBUG", log_format=log_format)
    application = create_app(settings, a.FakeKeys({a.KID: a.EC_KEY.public_key()}))
    configure_logging(settings, log_stream)

    def session() -> Iterator[Session]:
        with Session(migrated_engine, expire_on_commit=False) as opened:
            yield opened

    application.dependency_overrides[get_session] = session
    return TestClient(application, raise_server_exceptions=False)


def request_delete(client: TestClient, owner_id: uuid.UUID, person_id: uuid.UUID):
    token = a.make_token(a.valid_claims(sub=str(owner_id)))
    return client.delete(f"{PEOPLE}/{person_id}", headers={"Authorization": f"Bearer {token}"})


def break_audit_for(
    monkeypatch: pytest.MonkeyPatch, *failing: AuditEvent, error: Exception | None = None
) -> None:
    """Make writing these events fail, and no others."""

    def record(session: Session, owner_id: uuid.UUID, event: AuditEvent, **kwargs: Any) -> None:
        if event in failing:
            raise error or AppError(ErrorCode.SERVICE_UNAVAILABLE)
        record_event(session, owner_id, event, **kwargs)

    monkeypatch.setattr(people_service, "record_event", record)


# --- the summary -----------------------------------------------------------------------------


@pytest.mark.parametrize("notes", [0, 1, 3])
def test_the_summary_counts_only_this_persons_notes(
    migrated_engine: Engine,
    client: TestClient,
    owner: uuid.UUID,
    other_owner: uuid.UUID,
    notes: int,
) -> None:
    person = add_person(migrated_engine, owner, notes=notes)
    add_person(migrated_engine, owner, notes=2)
    add_person(migrated_engine, other_owner, notes=4)

    response = request_delete(client, owner, person)

    assert response.status_code == 200
    assert response.json() == {"deleted": True, "notes_deleted": notes}
    assert response.headers["Cache-Control"] == "no-store"
    assert (count(migrated_engine, Person, owner), count(migrated_engine, Note, owner)) == (1, 2)
    assert count(migrated_engine, Note, other_owner) == 4
    assert outcomes(migrated_engine, owner, person) == ["started", "completed"]


def test_someone_elses_or_a_missing_person_is_not_found_and_not_recorded(
    migrated_engine: Engine, client: TestClient, owner: uuid.UUID, other_owner: uuid.UUID
) -> None:
    theirs = add_person(migrated_engine, other_owner, notes=1)

    for person in (theirs, uuid.uuid4()):
        response = request_delete(client, owner, person)
        assert response.status_code == 404
        assert outcomes(migrated_engine, owner, person) == []

    assert outcomes(migrated_engine, other_owner, theirs) == []
    assert count(migrated_engine, Note, other_owner) == 1


# --- failures --------------------------------------------------------------------------------


def test_nothing_is_deleted_if_started_cannot_be_recorded(
    migrated_engine: Engine,
    client: TestClient,
    owner: uuid.UUID,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    person = add_person(migrated_engine, owner, notes=2)
    break_audit_for(monkeypatch, AuditEvent.PERSON_DELETION_STARTED)

    assert request_delete(client, owner, person).status_code == 503

    assert (count(migrated_engine, Person, owner), count(migrated_engine, Note, owner)) == (1, 2)
    assert outcomes(migrated_engine, owner, person) == []


def test_started_is_saved_before_anything_is_deleted(
    migrated_engine: Engine, owner: uuid.UUID, monkeypatch: pytest.MonkeyPatch
) -> None:
    person = add_person(migrated_engine, owner)
    seen: list[list[str]] = []
    original = notes_service.delete_all_notes

    def spy(*args: Any) -> int:
        seen.append(outcomes(migrated_engine, owner, person))  # Through another connection.
        return original(*args)

    monkeypatch.setattr(notes_service, "delete_all_notes", spy)
    with Session(migrated_engine) as session:
        assert people_service.delete_person(session, owner, person) == 0

    assert seen == [["started"]]


def test_the_deletion_is_undone_if_completed_cannot_be_recorded(
    migrated_engine: Engine,
    client: TestClient,
    owner: uuid.UUID,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    person = add_person(migrated_engine, owner, notes=2)
    break_audit_for(monkeypatch, AuditEvent.PERSON_DELETION_COMPLETED)

    assert request_delete(client, owner, person).status_code == 503

    assert (count(migrated_engine, Person, owner), count(migrated_engine, Note, owner)) == (1, 2)
    assert outcomes(migrated_engine, owner, person) == ["started", "failed"]
    # The user can try again.
    monkeypatch.undo()
    assert request_delete(client, owner, person).json()["notes_deleted"] == 2


@pytest.mark.parametrize("failed_is_recorded", [True, False])
def test_a_database_error_keeps_its_own_answer_and_reveals_nothing(
    migrated_engine: Engine,
    client: TestClient,
    log_stream: io.StringIO,
    owner: uuid.UUID,
    monkeypatch: pytest.MonkeyPatch,
    failed_is_recorded: bool,
) -> None:
    person = add_person(migrated_engine, owner, notes=2)

    def broken(session: Session, *_: object) -> int:
        session.execute(text("select * from table_that_does_not_exist_synthetic"))
        raise AssertionError("unreachable")

    monkeypatch.setattr(notes_service, "delete_all_notes", broken)
    if not failed_is_recorded:
        break_audit_for(
            monkeypatch,
            AuditEvent.PERSON_DELETION_FAILED,
            error=OperationalError(SECRET, {}, Exception(SECRET)),
        )

    response = request_delete(client, owner, person)

    # The answer is about the deletion, whether or not `failed` could be recorded.
    assert response.status_code == 500
    assert response.json()["error"]["code"] == "internal_error"
    assert (count(migrated_engine, Person, owner), count(migrated_engine, Note, owner)) == (1, 2)
    expected = ["started", "failed"] if failed_is_recorded else ["started"]
    assert outcomes(migrated_engine, owner, person) == expected
    for output in (response.text, log_stream.getvalue()):
        for value in (SECRET, str(owner), str(person), owner.hex, person.hex):
            assert value not in output


def test_failed_is_not_recorded_when_the_outcome_of_the_commit_is_unknown(
    migrated_engine: Engine, owner: uuid.UUID, monkeypatch: pytest.MonkeyPatch
) -> None:
    person = add_person(migrated_engine, owner, notes=1)
    commits = 0

    with Session(migrated_engine) as session:
        real_commit = session.commit

        def commit() -> None:
            # The server commits the deletion, but the reply never arrives. Later commits work, so
            # a wrong `failed` record would be saved and seen below.
            nonlocal commits
            real_commit()
            commits += 1
            if commits == 2:
                raise OperationalError("commit", {}, Exception("connection lost"))

        monkeypatch.setattr(session, "commit", commit)
        with pytest.raises(OperationalError):
            people_service.delete_person(session, owner, person)

    assert count(migrated_engine, Person, owner) == 0
    assert outcomes(migrated_engine, owner, person) == ["started", "completed"]


def test_a_normal_deletion_logs_no_content_or_identifiers(
    migrated_engine: Engine, client: TestClient, log_stream: io.StringIO, owner: uuid.UUID
) -> None:
    person = add_person(migrated_engine, owner, notes=1)

    assert request_delete(client, owner, person).status_code == 200

    logs = log_stream.getvalue()
    assert "request_completed" in logs
    for value in (SECRET, str(owner), str(person), owner.hex, person.hex):
        assert value not in logs


# --- simultaneous requests -------------------------------------------------------------------


def wait_until_blocked(engine: Engine, statement: str, timeout: float = 20.0) -> None:
    """Return once PostgreSQL shows a matching statement waiting for a lock."""
    query = text(
        "select count(*) from pg_stat_activity where datname = current_database() "
        "and pid <> pg_backend_pid() and wait_event_type = 'Lock' and query like :statement"
    )
    deadline = time.monotonic() + timeout
    with engine.connect().execution_options(isolation_level="AUTOCOMMIT") as connection:
        while time.monotonic() < deadline:
            if connection.execute(query, {"statement": statement}).scalar_one():
                return
            time.sleep(0.01)
    raise AssertionError("the statement never waited for a lock")


def in_thread(action: Callable[[], Any]) -> Callable[[], Any]:
    """Start `action`, and return a function that waits for its result."""
    outcome: dict[str, Any] = {}

    def work() -> None:
        try:
            outcome["value"] = action()
        except BaseException as error:  # Raised again in the test's own thread.
            outcome["error"] = error

    thread = threading.Thread(target=work)
    thread.start()

    def result() -> Any:
        thread.join(timeout=30)
        assert not thread.is_alive()
        if "error" in outcome:
            raise outcome["error"]
        return outcome["value"]

    return result


def delete_in_own_session(engine: Engine, owner_id: uuid.UUID, person_id: uuid.UUID) -> int | None:
    with Session(engine) as session:
        return people_service.delete_person(session, owner_id, person_id)


def test_a_note_added_just_before_the_deletion_is_counted(
    migrated_engine: Engine, owner: uuid.UUID
) -> None:
    person = add_person(migrated_engine, owner, notes=1)
    with Session(migrated_engine) as adding:
        adding.execute(insert(Note).values(owner_id=owner, person_id=person, content="late"))
        adding.flush()
        result = in_thread(lambda: delete_in_own_session(migrated_engine, owner, person))
        try:
            wait_until_blocked(migrated_engine, "SELECT people.id%FOR UPDATE")
        finally:
            adding.commit()

    assert result() == 2


def test_a_note_deleted_at_the_same_moment_is_not_counted(
    migrated_engine: Engine, owner: uuid.UUID
) -> None:
    person = add_person(migrated_engine, owner, notes=2)
    with Session(migrated_engine) as deleting:
        note = deleting.scalars(select(Note.id).where(Note.owner_id == owner).limit(1)).one()
        deleting.execute(delete(Note).where(Note.id == note))
        result = in_thread(lambda: delete_in_own_session(migrated_engine, owner, person))
        try:
            wait_until_blocked(migrated_engine, "DELETE FROM notes%")
        finally:
            deleting.commit()

    assert result() == 1


def test_two_deletions_at_once_report_one_success(
    migrated_engine: Engine, owner: uuid.UUID, monkeypatch: pytest.MonkeyPatch
) -> None:
    person = add_person(migrated_engine, owner, notes=2)
    # Hold the first deletion after it has locked the person, until the second is waiting.
    first_is_holding, release = threading.Event(), threading.Event()
    original = notes_service.delete_all_notes

    def hold(*args: Any) -> int:
        first_is_holding.set()
        assert release.wait(timeout=30)
        return original(*args)

    monkeypatch.setattr(notes_service, "delete_all_notes", hold)
    first = in_thread(lambda: delete_in_own_session(migrated_engine, owner, person))
    try:
        assert first_is_holding.wait(timeout=30)
        second = in_thread(lambda: delete_in_own_session(migrated_engine, owner, person))
        wait_until_blocked(migrated_engine, "SELECT people.id%FOR UPDATE")
    finally:
        release.set()

    assert (first(), second()) == (2, None)
    assert sorted(outcomes(migrated_engine, owner, person)) == [
        "completed",
        "failed",
        "started",
        "started",
    ]
