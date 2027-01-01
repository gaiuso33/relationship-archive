"""Audit records: what the database accepts, and how the service writes them (issue #100).

Synthetic data and a real PostgreSQL.
"""

import inspect as python_inspect
import io
import uuid
from collections.abc import Iterator
from typing import Annotated

import pytest
from alembic import command
from fastapi import Depends
from fastapi.testclient import TestClient
from sqlalchemy import Connection, Engine, delete, insert, inspect, select, text
from sqlalchemy.exc import DBAPIError, IntegrityError
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.core.errors import AppError, ErrorCode
from app.core.logging import configure_logging
from app.db.session import get_session
from app.main import API_V1_PREFIX, create_app
from app.models import AuditRecord, Person
from app.services.audit import AuditEvent, record_event
from tests.db_support import alembic_config, ensure_head

ALLOWED = {
    ("export.person", "issued"),
    ("export.person", "downloaded"),
    ("export.person", "refused"),
    ("export.archive", "issued"),
    ("export.archive", "downloaded"),
    ("export.archive", "refused"),
    ("person.deletion", "started"),
    ("person.deletion", "completed"),
    ("person.deletion", "failed"),
    ("reauthentication", "accepted"),
    ("reauthentication", "refused"),
}
# These concern no person, so they must not name one.
WITHOUT_PERSON = {pair for pair in ALLOWED if pair[0] in ("export.archive", "reauthentication")}


@pytest.fixture
def rolled_back(migrated_engine: Engine) -> Iterator[Connection]:
    connection = migrated_engine.connect()
    outer = connection.begin()
    try:
        yield connection
    finally:
        outer.rollback()
        connection.close()


@pytest.fixture
def owner(migrated_engine: Engine) -> Iterator[uuid.UUID]:
    """A synthetic owner whose committed rows are removed afterwards."""
    owner_id = uuid.uuid4()
    yield owner_id
    with Session(migrated_engine) as session:
        session.execute(delete(AuditRecord).where(AuditRecord.owner_id == owner_id))
        session.execute(delete(Person).where(Person.owner_id == owner_id))
        session.commit()


def add_record(
    connection: Connection, event_type: str, outcome: str, person_id: uuid.UUID | None
) -> uuid.UUID:
    record_id = uuid.uuid4()
    connection.execute(
        text(
            "insert into audit_events (id, owner_id, event_type, outcome, person_id) "
            "values (:id, :owner, :event_type, :outcome, :person)"
        ),
        {
            "id": record_id,
            "owner": uuid.uuid4(),
            "event_type": event_type,
            "outcome": outcome,
            "person": person_id,
        },
    )
    return record_id


def saved(engine: Engine, owner_id: uuid.UUID) -> list[tuple[str, str, uuid.UUID | None]]:
    """The owner's committed records, read through a separate connection."""
    statement = (
        select(AuditRecord.event_type, AuditRecord.outcome, AuditRecord.person_id)
        .where(AuditRecord.owner_id == owner_id)
        .order_by(AuditRecord.occurred_at)
    )
    with Session(engine) as session:
        return [tuple(row) for row in session.execute(statement)]


# --- the table -------------------------------------------------------------------------------


def test_table_shape(migrated_engine: Engine) -> None:
    with migrated_engine.connect() as connection:
        inspector = inspect(connection)
        columns = {c["name"]: c for c in inspector.get_columns("audit_events")}
        # A new column, above all a free-text one, needs a decision (ADR-005).
        assert set(columns) == {
            "id",
            "owner_id",
            "occurred_at",
            "event_type",
            "outcome",
            "person_id",
        }
        assert {name for name, c in columns.items() if c["nullable"]} == {"person_id"}
        # A deletion's record outlives the person, and users are not rows in this database.
        assert inspector.get_foreign_keys("audit_events") == []
        assert {c["name"] for c in inspector.get_check_constraints("audit_events")} == {
            "ck_audit_events_event_allowed",
            "ck_audit_events_person_id_required",
            "ck_audit_events_person_id_not_allowed",
        }
        indexes = {i["name"]: i["column_names"] for i in inspector.get_indexes("audit_events")}
        assert indexes == {"ix_audit_events_owner_id_occurred_at": ["owner_id", "occurred_at"]}


def test_the_service_and_the_approved_list_agree() -> None:
    assert {event.value for event in AuditEvent} == ALLOWED


@pytest.mark.parametrize(
    "event_type",
    ["export.person", "person.deletion", "reauthentication", "export.archive", "archive", ""],
)
@pytest.mark.parametrize(
    "outcome",
    [
        "issued",
        "downloaded",
        "refused",
        "started",
        "completed",
        "failed",
        "accepted",
        "Synthetic note",
        "",
    ],
)
def test_the_database_accepts_only_the_approved_pairs(
    rolled_back: Connection, event_type: str, outcome: str
) -> None:
    person = None if event_type in ("export.archive", "reauthentication") else uuid.uuid4()
    if (event_type, outcome) in ALLOWED:
        add_record(rolled_back, event_type, outcome, person)
        return
    with pytest.raises(IntegrityError) as caught:
        add_record(rolled_back, event_type, outcome, person)
    assert "ck_audit_events_event_allowed" in str(caught.value.orig)


@pytest.mark.parametrize(("event_type", "outcome"), sorted(ALLOWED))
def test_only_some_events_may_lack_a_person(
    rolled_back: Connection, event_type: str, outcome: str
) -> None:
    if (event_type, outcome) in WITHOUT_PERSON | {("export.person", "refused")}:
        add_record(rolled_back, event_type, outcome, None)
        return
    with pytest.raises(IntegrityError) as caught:
        add_record(rolled_back, event_type, outcome, None)
    assert "ck_audit_events_person_id_required" in str(caught.value.orig)


@pytest.mark.parametrize(("event_type", "outcome"), sorted(WITHOUT_PERSON))
def test_events_about_no_person_may_not_name_one(
    rolled_back: Connection, event_type: str, outcome: str
) -> None:
    with pytest.raises(IntegrityError) as caught:
        add_record(rolled_back, event_type, outcome, uuid.uuid4())
    assert "ck_audit_events_person_id_not_allowed" in str(caught.value.orig)


@pytest.mark.parametrize(
    "change",
    ["outcome = 'completed'", "owner_id = gen_random_uuid()", "occurred_at = now()", "id = id"],
)
def test_the_database_refuses_changes_to_a_record(rolled_back: Connection, change: str) -> None:
    record_id = add_record(rolled_back, "person.deletion", "started", uuid.uuid4())

    with pytest.raises(IntegrityError) as caught:
        with rolled_back.begin_nested():
            rolled_back.execute(
                text(f"update audit_events set {change} where id = :id"), {"id": record_id}
            )

    assert caught.value.orig.sqlstate == "23001"
    outcome = rolled_back.execute(
        text("select outcome from audit_events where id = :id"), {"id": record_id}
    )
    assert outcome.scalar_one() == "started"


def test_downgrade_removes_the_table_and_its_function_and_keeps_the_archive(
    migrated_engine: Engine,
) -> None:
    def functions(connection: Connection) -> int:
        query = "select count(*) from pg_proc where proname = 'audit_events_refuse_update'"
        return connection.execute(text(query)).scalar_one()

    connection = migrated_engine.connect()
    outer = connection.begin()
    try:
        add_record(connection, "person.deletion", "started", uuid.uuid4())
        config = alembic_config(connection)
        assert functions(connection) == 1

        command.downgrade(config, "0003")
        assert set(inspect(connection).get_table_names()) == {"alembic_version", "people", "notes"}
        assert functions(connection) == 0

        command.upgrade(config, "head")
        assert functions(connection) == 1
        count = connection.execute(text("select count(*) from audit_events")).scalar_one()
        assert count == 0
    finally:
        outer.rollback()
        connection.close()
        ensure_head(migrated_engine)


def test_downgrade_removes_only_the_reauthentication_records(migrated_engine: Engine) -> None:
    connection = migrated_engine.connect()
    outer = connection.begin()
    try:
        connection.execute(text("delete from audit_events"))
        add_record(connection, "reauthentication", "accepted", None)
        kept = {
            add_record(connection, "person.deletion", "started", uuid.uuid4()),
            add_record(connection, "export.person", "refused", None),
        }
        config = alembic_config(connection)

        command.downgrade(config, "0005")

        assert "reauthentications" not in inspect(connection).get_table_names()
        assert set(connection.execute(text("select id from audit_events")).scalars()) == kept
        with pytest.raises(IntegrityError):
            with connection.begin_nested():
                add_record(connection, "reauthentication", "accepted", None)
        with pytest.raises(IntegrityError):
            with connection.begin_nested():
                add_record(connection, "person.deletion", "started", None)

        command.upgrade(config, "head")
        add_record(connection, "reauthentication", "refused", None)
    finally:
        outer.rollback()
        connection.close()
        ensure_head(migrated_engine)


def test_downgrade_removes_only_what_belongs_to_the_archive_export(
    migrated_engine: Engine,
) -> None:
    add_ticket = text(
        "insert into export_tickets "
        "(token_hash, owner_id, scope, person_id, created_at, expires_at) "
        "values (sha256(:scope), :owner, convert_from(:scope, 'UTF8'), :person, "
        "now(), now() + interval '2 minutes')"
    )
    connection = migrated_engine.connect()
    outer = connection.begin()
    try:
        connection.execute(text("delete from audit_events"))
        connection.execute(text("delete from export_tickets"))
        owner_id, person = uuid.uuid4(), uuid.uuid4()
        connection.execute(
            text("insert into people (id, owner_id, display_name) values (:p, :o, 'Synthetic')"),
            {"p": person, "o": owner_id},
        )
        for scope, person_id in ((b"person", person), (b"archive", None)):
            connection.execute(add_ticket, {"scope": scope, "owner": owner_id, "person": person_id})
        add_record(connection, "export.archive", "issued", None)
        kept = {
            add_record(connection, "reauthentication", "accepted", None),
            add_record(connection, "export.person", "issued", person),
        }
        config = alembic_config(connection)

        command.downgrade(config, "0006")

        assert set(connection.execute(text("select id from audit_events")).scalars()) == kept
        scopes = text("select scope from export_tickets")
        assert connection.execute(scopes).scalars().all() == ["person"]
        for event_type, person_id in (("export.archive", None), ("reauthentication", person)):
            with pytest.raises(IntegrityError):
                with connection.begin_nested():
                    add_record(connection, event_type, "refused", person_id)
        with pytest.raises(IntegrityError):
            with connection.begin_nested():
                connection.execute(
                    add_ticket, {"scope": b"archive", "owner": owner_id, "person": person}
                )
        (column,) = (
            c for c in inspect(connection).get_columns("export_tickets") if c["name"] == "person_id"
        )
        assert column["nullable"] is False

        command.upgrade(config, "head")
        add_record(connection, "export.archive", "refused", None)
        connection.execute(add_ticket, {"scope": b"archive", "owner": owner_id, "person": None})
    finally:
        outer.rollback()
        connection.close()
        ensure_head(migrated_engine)


# --- the service -----------------------------------------------------------------------------


def test_the_service_has_no_parameter_for_text_or_arbitrary_data() -> None:
    parameters = python_inspect.signature(record_event).parameters
    assert {name: p.annotation for name, p in parameters.items()} == {
        "session": Session,
        "owner_id": uuid.UUID,
        "event": AuditEvent,
        "person_id": uuid.UUID | None,
    }


@pytest.mark.parametrize("event", list(AuditEvent))
def test_records_every_event(migrated_engine: Engine, owner: uuid.UUID, event: AuditEvent) -> None:
    person = None if event.value in WITHOUT_PERSON else uuid.uuid4()
    with Session(migrated_engine) as session:
        record_event(session, owner, event, person_id=person)
        session.commit()

    assert saved(migrated_engine, owner) == [(*event.value, person)]


def test_refuses_an_event_that_is_not_on_the_list(
    migrated_engine: Engine, owner: uuid.UUID
) -> None:
    with Session(migrated_engine) as session:
        with pytest.raises(ValueError):
            record_event(session, owner, "person.renamed")  # type: ignore[arg-type]
        session.commit()

    assert saved(migrated_engine, owner) == []


def test_does_not_commit(migrated_engine: Engine, owner: uuid.UUID) -> None:
    with Session(migrated_engine) as session:
        record_event(session, owner, AuditEvent.PERSON_EXPORT_REFUSED)
        assert saved(migrated_engine, owner) == []


def test_a_record_and_its_action_are_saved_or_undone_together(
    migrated_engine: Engine, owner: uuid.UUID
) -> None:
    with Session(migrated_engine) as session:
        person = Person(owner_id=owner, display_name="Synthetic")
        session.add(person)
        session.commit()
        person_id = person.id
        remaining = select(Person.id).where(Person.owner_id == owner)

        record_event(session, owner, AuditEvent.PERSON_DELETION_STARTED, person_id=person_id)
        session.commit()

        session.execute(delete(Person).where(Person.id == person_id, Person.owner_id == owner))
        record_event(session, owner, AuditEvent.PERSON_DELETION_COMPLETED, person_id=person_id)
        session.rollback()
        assert session.scalars(remaining).all() == [person_id]
        started = ("person.deletion", "started", person_id)
        assert saved(migrated_engine, owner) == [started]

        session.execute(delete(Person).where(Person.id == person_id, Person.owner_id == owner))
        record_event(session, owner, AuditEvent.PERSON_DELETION_COMPLETED, person_id=person_id)
        session.commit()
        assert session.scalars(remaining).all() == []

    # The records outlive the person they refer to.
    completed = ("person.deletion", "completed", person_id)
    assert saved(migrated_engine, owner) == [started, completed]


def test_after_a_failed_write_nothing_else_can_be_saved(
    migrated_engine: Engine, owner: uuid.UUID
) -> None:
    """Even if a caller ignored the error, its action would not be saved without its record."""
    with Session(migrated_engine) as session:
        session.add(Person(owner_id=owner, display_name="Synthetic"))
        session.flush()
        with pytest.raises(AppError) as caught:
            # A missing person is refused by the database.
            record_event(session, owner, AuditEvent.PERSON_DELETION_COMPLETED)
        assert caught.value.code is ErrorCode.SERVICE_UNAVAILABLE
        # Neither work done before the failure nor work attempted after it can be saved.
        with pytest.raises(DBAPIError):
            session.execute(insert(Person).values(owner_id=owner, display_name="Synthetic"))
        session.commit()

    with Session(migrated_engine) as session:
        assert session.scalars(select(Person.id).where(Person.owner_id == owner)).all() == []


def test_a_problem_with_the_callers_own_changes_is_not_an_audit_failure(
    migrated_engine: Engine, owner: uuid.UUID
) -> None:
    with Session(migrated_engine) as session:
        session.add(Person(owner_id=owner, display_name="   "))
        record_event(session, owner, AuditEvent.PERSON_EXPORT_REFUSED)
        with pytest.raises(IntegrityError):
            session.commit()

    assert saved(migrated_engine, owner) == []


@pytest.mark.parametrize("fault", ["missing table", "refused by a constraint"])
def test_a_failed_write_answers_503_and_reveals_nothing(
    migrated_engine: Engine,
    db_session: Session,
    test_settings: Settings,
    log_stream: io.StringIO,
    fault: str,
) -> None:
    owner_id, person_id = uuid.uuid4(), uuid.uuid4()
    application = create_app(test_settings)
    application.dependency_overrides[get_session] = lambda: db_session

    @application.post(f"{API_V1_PREFIX}/probe/audit")
    def probe(session: Annotated[Session, Depends(get_session)]) -> None:
        record_event(session, owner_id, AuditEvent.PERSON_DELETION_STARTED, person_id=person_id)

    # Undone after the test, like everything in `db_session`.
    if fault == "missing table":
        db_session.execute(text("drop table audit_events"))
    else:
        db_session.execute(
            # `not valid`: applies to new rows only, whatever the table already holds.
            text(
                "alter table audit_events add constraint synthetic "
                "check (outcome = 'none') not valid"
            )
        )
    db_session.commit()
    configure_logging(test_settings, log_stream)

    response = TestClient(application, raise_server_exceptions=False).post(
        f"{API_V1_PREFIX}/probe/audit"
    )

    assert response.status_code == 503
    assert response.json()["error"]["code"] == "service_unavailable"
    logs = log_stream.getvalue()
    assert "audit_write_failed" in logs
    for output in (response.text, logs):
        for value in (owner_id, person_id):
            assert str(value) not in output
            assert value.hex not in output
        assert "insert into" not in output.lower()
