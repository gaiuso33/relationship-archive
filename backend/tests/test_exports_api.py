"""Exporting one person: the file, the ticket and the audit records (issue #104, ADR-005).

These tests commit, because what is saved at each step is the point. Every test uses its own
synthetic owners, whose rows are removed afterwards.
"""

import hashlib
import io
import json
import re
import threading
import time
import uuid
from collections.abc import Callable, Iterator
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, date, datetime, timedelta
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, delete, func, insert, select, text, update
from sqlalchemy.exc import IntegrityError, OperationalError
from sqlalchemy.orm import Session

from app.core.errors import AppError, ErrorCode
from app.core.logging import configure_logging
from app.db.session import get_session
from app.main import API_V1_PREFIX, create_app
from app.models import AuditRecord, ExportTicket, Note, Person
from app.services import exports as exports_service
from app.services import notes as notes_service
from app.services import people as people_service
from app.services.audit import AuditEvent, record_event
from tests import auth_support as a
from tests.concurrency_support import in_thread, wait_until_blocked

EXPORTS = f"{API_V1_PREFIX}/exports"
DOWNLOAD = f"{EXPORTS}/download"
SECRET = "SyntheticTextNeverLogThis"
WRITTEN = datetime(2026, 12, 1, 9, 0, tzinfo=UTC)
UNKNOWN_TICKET = "A" * 43


@pytest.fixture
def owners(migrated_engine: Engine) -> Iterator[tuple[uuid.UUID, uuid.UUID]]:
    ids = (uuid.uuid4(), uuid.uuid4())
    yield ids
    with Session(migrated_engine) as session:
        for model in (AuditRecord, Person):  # Notes and tickets go with their person.
            session.execute(delete(model).where(model.owner_id.in_(ids)))
        session.commit()


@pytest.fixture
def owner(owners: tuple[uuid.UUID, uuid.UUID]) -> uuid.UUID:
    return owners[0]


@pytest.fixture
def other_owner(owners: tuple[uuid.UUID, uuid.UUID]) -> uuid.UUID:
    return owners[1]


@pytest.fixture
def client(migrated_engine: Engine, log_stream: io.StringIO) -> TestClient:
    settings = a.auth_settings(log_level="DEBUG", log_format="json")
    application = create_app(settings, a.FakeKeys({a.KID: a.EC_KEY.public_key()}))
    configure_logging(settings, log_stream)

    def session() -> Iterator[Session]:
        with Session(migrated_engine, expire_on_commit=False) as opened:
            yield opened

    application.dependency_overrides[get_session] = session
    return TestClient(application, raise_server_exceptions=False)


def add_person(
    engine: Engine, owner_id: uuid.UUID, name: str = SECRET, notes: tuple[str, ...] = (), **fields
) -> uuid.UUID:
    """Add a person, with notes written one minute apart in the given order."""
    person_id = uuid.uuid4()
    with Session(engine) as session:
        session.execute(
            insert(Person).values(id=person_id, owner_id=owner_id, display_name=name, **fields)
        )
        for minute, content in enumerate(notes):
            at = WRITTEN + timedelta(minutes=minute)
            session.execute(
                insert(Note).values(
                    owner_id=owner_id,
                    person_id=person_id,
                    content=content,
                    created_at=at,
                    updated_at=at,
                )
            )
        session.commit()
    return person_id


def post(client: TestClient, owner_id: uuid.UUID, path: str, body: dict[str, Any]):
    token = a.make_token(a.valid_claims(sub=str(owner_id)))
    return client.post(path, json=body, headers={"Authorization": f"Bearer {token}"})


def ask(client: TestClient, owner_id: uuid.UUID, person_id: uuid.UUID):
    return post(client, owner_id, EXPORTS, {"scope": "person", "person_id": str(person_id)})


def ticket_for(client: TestClient, owner_id: uuid.UUID, person_id: uuid.UUID) -> str:
    response = ask(client, owner_id, person_id)
    assert response.status_code == 201
    return response.json()["ticket"]


def redeem(client: TestClient, owner_id: uuid.UUID, ticket: str):
    return post(client, owner_id, DOWNLOAD, {"scope": "person", "ticket": ticket})


def audit(engine: Engine, owner_id: uuid.UUID) -> list[tuple[str, uuid.UUID | None]]:
    """The owner's saved export records, oldest first."""
    query = (
        select(AuditRecord.outcome, AuditRecord.person_id)
        .where(AuditRecord.owner_id == owner_id, AuditRecord.event_type == "export.person")
        .order_by(AuditRecord.occurred_at)
    )
    with Session(engine) as session:
        return [tuple(row) for row in session.execute(query)]


def tickets(engine: Engine, owner_id: uuid.UUID) -> list[ExportTicket]:
    with Session(engine) as session:
        query = select(ExportTicket).where(ExportTicket.owner_id == owner_id)
        return list(session.scalars(query))


def expire_tickets(engine: Engine, owner_id: uuid.UUID) -> None:
    with Session(engine) as session:
        session.execute(
            update(ExportTicket)
            .where(ExportTicket.owner_id == owner_id)
            .values(
                created_at=ExportTicket.created_at - timedelta(minutes=2),
                expires_at=ExportTicket.expires_at - timedelta(minutes=2),
            )
        )
        session.commit()


def break_audit_for(monkeypatch: pytest.MonkeyPatch, failing: AuditEvent) -> None:
    def record(session: Session, owner_id: uuid.UUID, event: AuditEvent, **kwargs: Any) -> None:
        if event is failing:
            raise AppError(ErrorCode.SERVICE_UNAVAILABLE)
        record_event(session, owner_id, event, **kwargs)

    monkeypatch.setattr(exports_service, "record_event", record)


# --- the file --------------------------------------------------------------------------------


def test_the_file_has_exactly_the_approved_content(
    migrated_engine: Engine, client: TestClient, owner: uuid.UUID, other_owner: uuid.UUID
) -> None:
    person = add_person(
        migrated_engine,
        owner,
        "Sample Pérson",
        notes=("first", "second\nline", "third 🎂"),
        birthday=date(1990, 5, 4),
        timezone="Africa/Lagos",
        interests=["synthetic interest"],
        preferences=["synthetic preference"],
        created_at=WRITTEN,
        updated_at=WRITTEN + timedelta(days=1),
    )
    add_person(migrated_engine, owner, "Someone Else", notes=("not this one",))
    add_person(migrated_engine, other_owner, "A Stranger", notes=("nor this one",))
    before = datetime.now(UTC)

    response = redeem(client, owner, ticket_for(client, owner, person))

    assert response.status_code == 200
    assert response.headers["Content-Type"] == "application/json"
    assert response.headers["Cache-Control"] == "no-store"
    assert re.fullmatch(
        r'attachment; filename="relationship-archive-export-\d{4}-\d{2}-\d{2}\.json"',
        response.headers["Content-Disposition"],
    )
    file = json.loads(response.content.decode("utf-8"))
    exported_at = file.pop("exported_at")
    assert exported_at.endswith("Z")
    assert before <= datetime.fromisoformat(exported_at) <= datetime.now(UTC)
    assert exported_at[:10] in response.headers["Content-Disposition"]
    assert file == {
        "format": "relationship-archive-export",
        "format_version": 1,
        "scope": "person",
        "people": [
            {
                "display_name": "Sample Pérson",
                "birthday": "1990-05-04",
                "timezone": "Africa/Lagos",
                "interests": ["synthetic interest"],
                "preferences": ["synthetic preference"],
                "created_at": "2026-12-01T09:00:00Z",
                "updated_at": "2026-12-02T09:00:00Z",
                "notes": [
                    {"content": content, "created_at": at, "updated_at": at}
                    for content, at in (
                        ("third 🎂", "2026-12-01T09:02:00Z"),
                        ("second\nline", "2026-12-01T09:01:00Z"),
                        ("first", "2026-12-01T09:00:00Z"),
                    )
                ],
            }
        ],
    }
    assert "Pérson" in response.text  # Readable text, not escape codes.


def test_empty_fields_are_kept(
    migrated_engine: Engine, client: TestClient, owner: uuid.UUID
) -> None:
    person = add_person(migrated_engine, owner)

    (exported,) = redeem(client, owner, ticket_for(client, owner, person)).json()["people"]

    assert exported["birthday"] is None and exported["timezone"] is None
    assert exported["interests"] == exported["preferences"] == exported["notes"] == []


def test_every_note_is_exported_not_one_page(
    migrated_engine: Engine, client: TestClient, owner: uuid.UUID
) -> None:
    person = add_person(migrated_engine, owner, notes=tuple(str(n) for n in range(250)))

    (exported,) = redeem(client, owner, ticket_for(client, owner, person)).json()["people"]

    assert [note["content"] for note in exported["notes"]] == [str(n) for n in range(249, -1, -1)]


def test_the_file_holds_no_identifiers(
    migrated_engine: Engine, client: TestClient, owner: uuid.UUID
) -> None:
    person = add_person(migrated_engine, owner, notes=("synthetic",))
    with Session(migrated_engine) as session:
        note = session.scalars(select(Note.id).where(Note.owner_id == owner)).one()
    ticket = ticket_for(client, owner, person)

    text_of_file = redeem(client, owner, ticket).text

    for value in (owner, person, note):
        assert str(value) not in text_of_file and value.hex not in text_of_file
    assert ticket not in text_of_file
    keys = set(re.findall(r'"(\w+)":', text_of_file))
    assert not {key for key in keys if key == "id" or key.endswith("_id")}
    assert not keys & {"owner", "email", "sub", "user"}


# --- the ticket ------------------------------------------------------------------------------


def test_a_ticket_lasts_two_minutes_and_only_its_hash_is_stored(
    migrated_engine: Engine, client: TestClient, owner: uuid.UUID
) -> None:
    person = add_person(migrated_engine, owner)

    response = ask(client, owner, person)

    assert response.headers["Cache-Control"] == "no-store"
    assert set(response.json()) == {"ticket", "expires_at"}
    ticket = response.json()["ticket"]
    assert re.fullmatch(r"[A-Za-z0-9_-]{43}", ticket)  # 256 bits
    (row,) = tickets(migrated_engine, owner)
    assert row.token_hash == hashlib.sha256(ticket.encode()).digest()
    assert row.expires_at - row.created_at == timedelta(minutes=2)
    assert datetime.fromisoformat(response.json()["expires_at"]) == row.expires_at
    assert (row.person_id, row.scope, row.consumed_at) == (person, "person", None)
    assert ticket_for(client, owner, person) != ticket


def test_a_missing_or_someone_elses_person_is_not_found_and_not_recorded(
    migrated_engine: Engine, client: TestClient, owner: uuid.UUID, other_owner: uuid.UUID
) -> None:
    theirs = add_person(migrated_engine, other_owner)

    answers = [ask(client, owner, person) for person in (theirs, uuid.uuid4())]

    assert [answer.status_code for answer in answers] == [404, 404]
    for who in (owner, other_owner):
        assert audit(migrated_engine, who) == []
        assert tickets(migrated_engine, who) == []


def test_every_unusable_ticket_gets_the_same_answer_and_is_recorded(
    migrated_engine: Engine, client: TestClient, owner: uuid.UUID, other_owner: uuid.UUID
) -> None:
    person = add_person(migrated_engine, owner)
    theirs = add_person(migrated_engine, other_owner)
    their_ticket = ticket_for(client, other_owner, theirs)
    used = ticket_for(client, owner, person)
    assert redeem(client, owner, used).status_code == 200
    answers = [redeem(client, owner, t) for t in (UNKNOWN_TICKET, their_ticket, used)]
    expired = ticket_for(client, owner, person)
    expire_tickets(migrated_engine, owner)
    answers.append(redeem(client, owner, expired))

    assert [answer.status_code for answer in answers] == [404] * 4
    errors = [answer.json()["error"] for answer in answers]
    assert len({(error["code"], error["message"]) for error in errors}) == 1
    assert all(set(error) == {"code", "message", "request_id"} for error in errors)
    assert audit(migrated_engine, owner) == [
        ("issued", person),
        ("downloaded", person),
        ("refused", None),
        ("refused", None),
        ("refused", None),
        ("issued", person),
        ("refused", None),
    ]
    # The other user's ticket still works for them, and they have no record of the attempt.
    assert redeem(client, other_owner, their_ticket).status_code == 200
    assert audit(migrated_engine, other_owner) == [("issued", theirs), ("downloaded", theirs)]


@pytest.mark.parametrize(
    ("path", "body"),
    [
        (EXPORTS, {"scope": "synthetic"}),
        (EXPORTS, {}),
        (EXPORTS, {"scope": "archive", "person_id": str(uuid.uuid4())}),
        (EXPORTS, {"scope": "person"}),
        (EXPORTS, {"scope": "person", "person_id": "x"}),
        (EXPORTS, {"scope": "person", "person_id": str(uuid.uuid4()), "owner_id": "x"}),
        (DOWNLOAD, {"scope": "synthetic", "ticket": UNKNOWN_TICKET}),
        (DOWNLOAD, {"scope": "archive", "ticket": "x"}),
        (DOWNLOAD, {"ticket": UNKNOWN_TICKET}),
        (DOWNLOAD, {"scope": "person", "ticket": ""}),
        (DOWNLOAD, {"scope": "person", "ticket": UNKNOWN_TICKET + "\n"}),
        (DOWNLOAD, {"scope": "person", "ticket": "é" * 43}),
    ],
)
def test_a_malformed_request_is_invalid_and_not_recorded(
    migrated_engine: Engine, client: TestClient, owner: uuid.UUID, path: str, body: dict[str, Any]
) -> None:
    assert post(client, owner, path, body).status_code == 422
    assert audit(migrated_engine, owner) == []


@pytest.mark.parametrize("path", [EXPORTS, DOWNLOAD])
def test_a_token_is_required(client: TestClient, path: str) -> None:
    assert client.post(path, json={}).status_code == 401


def test_asking_again_removes_only_the_owners_used_and_expired_tickets(
    migrated_engine: Engine, client: TestClient, owner: uuid.UUID, other_owner: uuid.UUID
) -> None:
    person = add_person(migrated_engine, owner)
    ticket_for(client, other_owner, add_person(migrated_engine, other_owner))
    expire_tickets(migrated_engine, other_owner)
    ticket_for(client, owner, person)
    expire_tickets(migrated_engine, owner)
    used = ticket_for(client, owner, person)
    redeem(client, owner, used)
    unused = ticket_for(client, owner, person)

    latest = ticket_for(client, owner, person)

    kept = {row.token_hash for row in tickets(migrated_engine, owner)}
    assert kept == {hashlib.sha256(t.encode()).digest() for t in (unused, latest)}
    assert len(tickets(migrated_engine, other_owner)) == 1


# --- failures --------------------------------------------------------------------------------


def test_no_ticket_is_given_if_issued_cannot_be_recorded(
    migrated_engine: Engine, client: TestClient, owner: uuid.UUID, monkeypatch: pytest.MonkeyPatch
) -> None:
    person = add_person(migrated_engine, owner)
    break_audit_for(monkeypatch, AuditEvent.PERSON_EXPORT_ISSUED)

    assert ask(client, owner, person).status_code == 503

    assert tickets(migrated_engine, owner) == []


def test_no_file_is_given_if_downloaded_cannot_be_recorded(
    migrated_engine: Engine, client: TestClient, owner: uuid.UUID, monkeypatch: pytest.MonkeyPatch
) -> None:
    person = add_person(migrated_engine, owner)
    ticket = ticket_for(client, owner, person)
    break_audit_for(monkeypatch, AuditEvent.PERSON_EXPORT_DOWNLOADED)

    response = redeem(client, owner, ticket)

    assert response.status_code == 503
    assert SECRET not in response.text
    assert audit(migrated_engine, owner) == [("issued", person)]
    monkeypatch.undo()
    assert redeem(client, owner, ticket).status_code == 200


def test_a_refusal_that_cannot_be_recorded_is_unavailable(
    client: TestClient, owner: uuid.UUID, monkeypatch: pytest.MonkeyPatch
) -> None:
    break_audit_for(monkeypatch, AuditEvent.PERSON_EXPORT_REFUSED)

    assert redeem(client, owner, UNKNOWN_TICKET).status_code == 503


@pytest.mark.parametrize("step", ["reading the notes", "writing the file"])
def test_the_ticket_still_works_after_the_file_could_not_be_built(
    migrated_engine: Engine,
    client: TestClient,
    log_stream: io.StringIO,
    owner: uuid.UUID,
    monkeypatch: pytest.MonkeyPatch,
    step: str,
) -> None:
    person = add_person(migrated_engine, owner, notes=(SECRET,))
    ticket = ticket_for(client, owner, person)

    def broken(*_: object, **__: object) -> None:
        raise ValueError(SECRET)

    if step == "reading the notes":
        monkeypatch.setattr(notes_service, "list_all_notes", broken)
    else:
        monkeypatch.setattr(exports_service.ExportFile, "model_dump_json", broken)

    response = redeem(client, owner, ticket)

    assert response.status_code == 500
    for value in (SECRET, ticket, str(owner), str(person)):
        assert value not in response.text
        assert value not in log_stream.getvalue()
    assert audit(migrated_engine, owner) == [("issued", person)]
    monkeypatch.undo()
    assert redeem(client, owner, ticket).status_code == 200


def test_no_file_is_given_if_the_commit_fails(
    migrated_engine: Engine, owner: uuid.UUID, monkeypatch: pytest.MonkeyPatch
) -> None:
    person = add_person(migrated_engine, owner)
    with Session(migrated_engine) as session:
        issued = exports_service.issue_person_ticket(session, owner, person)
    assert issued is not None

    def commit() -> None:
        raise OperationalError("commit", {}, Exception("connection lost"))

    with Session(migrated_engine) as session:
        monkeypatch.setattr(session, "commit", commit)
        with pytest.raises(OperationalError):
            exports_service.redeem_person_ticket(session, owner, issued.ticket)


def test_a_normal_export_logs_no_content_ticket_or_identifiers(
    migrated_engine: Engine, client: TestClient, log_stream: io.StringIO, owner: uuid.UUID
) -> None:
    person = add_person(migrated_engine, owner, notes=(SECRET,))
    ticket = ticket_for(client, owner, person)
    assert redeem(client, owner, ticket).status_code == 200

    logs = log_stream.getvalue()
    assert EXPORTS in logs and DOWNLOAD in logs
    for value in (SECRET, ticket, str(owner), str(person), owner.hex, person.hex):
        assert value not in logs


# --- simultaneous requests -------------------------------------------------------------------


def issue(engine: Engine, owner_id: uuid.UUID, person_id: uuid.UUID) -> str | None:
    with Session(engine, expire_on_commit=False) as session:
        issued = exports_service.issue_person_ticket(session, owner_id, person_id)
        return issued.ticket if issued else None


def use(engine: Engine, owner_id: uuid.UUID, ticket: str) -> bool:
    with Session(engine) as session:
        return exports_service.redeem_person_ticket(session, owner_id, ticket) is not None


def remove(engine: Engine, owner_id: uuid.UUID, person_id: uuid.UUID) -> int | None:
    with Session(engine) as session:
        return people_service.delete_person(session, owner_id, person_id)


def test_a_ticket_used_many_times_at_once_works_once(
    migrated_engine: Engine, owner: uuid.UUID
) -> None:
    person = add_person(migrated_engine, owner)
    for _ in range(10):
        ticket = issue(migrated_engine, owner, person)
        assert ticket is not None
        barrier = threading.Barrier(8)

        def attempt(_: int, ticket: str = ticket, barrier: threading.Barrier = barrier) -> bool:
            barrier.wait(timeout=30)
            return use(migrated_engine, owner, ticket)

        with ThreadPoolExecutor(8) as pool:
            assert sum(pool.map(attempt, range(8))) == 1


def held(
    monkeypatch: pytest.MonkeyPatch, target: Any, name: str
) -> tuple[threading.Event, threading.Event]:
    """Make a function wait, after reporting that it was reached, until it is released."""
    reached, release = threading.Event(), threading.Event()
    original: Callable[..., Any] = getattr(target, name)

    def hold(*args: Any, **kwargs: Any) -> Any:
        reached.set()
        assert release.wait(timeout=30)
        return original(*args, **kwargs)

    monkeypatch.setattr(target, name, hold)
    return reached, release


def test_a_second_use_waits_for_the_first_and_is_refused(
    migrated_engine: Engine, owner: uuid.UUID, monkeypatch: pytest.MonkeyPatch
) -> None:
    ticket = issue(migrated_engine, owner, add_person(migrated_engine, owner))
    assert ticket is not None
    reached, release = held(monkeypatch, notes_service, "list_all_notes")
    first = in_thread(lambda: use(migrated_engine, owner, ticket))
    try:
        assert reached.wait(timeout=30)
        second = in_thread(lambda: use(migrated_engine, owner, ticket))
        wait_until_blocked(migrated_engine, "UPDATE export_tickets%")
    finally:
        release.set()

    assert (first(), second()) == (True, False)


def test_deleting_the_person_makes_the_ticket_useless(
    migrated_engine: Engine, client: TestClient, owner: uuid.UUID
) -> None:
    person = add_person(migrated_engine, owner)
    ticket = ticket_for(client, owner, person)
    assert remove(migrated_engine, owner, person) == 0

    assert redeem(client, owner, ticket).status_code == 404

    assert tickets(migrated_engine, owner) == []
    assert audit(migrated_engine, owner) == [("issued", person), ("refused", None)]


def test_a_deletion_waits_for_a_download_that_has_begun(
    migrated_engine: Engine, owner: uuid.UUID, monkeypatch: pytest.MonkeyPatch
) -> None:
    person = add_person(migrated_engine, owner, notes=("one", "two"))
    ticket = issue(migrated_engine, owner, person)
    assert ticket is not None
    reached, release = held(monkeypatch, notes_service, "list_all_notes")

    def download() -> bytes:
        with Session(migrated_engine) as session:
            result = exports_service.redeem_person_ticket(session, owner, ticket)
            assert result is not None
            return result.content

    file = in_thread(download)
    try:
        assert reached.wait(timeout=30)
        deletion = in_thread(lambda: remove(migrated_engine, owner, person))
        wait_until_blocked(migrated_engine, "DELETE FROM people%")
    finally:
        release.set()

    assert len(json.loads(file())["people"][0]["notes"]) == 2
    assert deletion() == 2


def test_a_ticket_asked_for_during_a_deletion_is_not_found(
    migrated_engine: Engine, owner: uuid.UUID, monkeypatch: pytest.MonkeyPatch
) -> None:
    person = add_person(migrated_engine, owner)
    # An old ticket, so that removing it could deadlock with the deletion if the order were wrong.
    issue(migrated_engine, owner, person)
    expire_tickets(migrated_engine, owner)
    reached, release = held(monkeypatch, notes_service, "delete_all_notes")
    deletion = in_thread(lambda: remove(migrated_engine, owner, person))
    try:
        assert reached.wait(timeout=30)
        asking = in_thread(lambda: issue(migrated_engine, owner, person))
        wait_until_blocked(migrated_engine, "INSERT INTO export_tickets%")
    finally:
        release.set()

    assert deletion() == 0
    assert asking() is None
    assert audit(migrated_engine, owner) == [("issued", person)]


def test_asking_does_not_wait_for_a_download_in_progress(
    migrated_engine: Engine, owner: uuid.UUID, monkeypatch: pytest.MonkeyPatch
) -> None:
    person = add_person(migrated_engine, owner)
    monkeypatch.setattr(exports_service, "TICKET_LIFETIME", timedelta(seconds=2))
    ticket = issue(migrated_engine, owner, person)
    assert ticket is not None
    (row,) = tickets(migrated_engine, owner)
    reached, release = held(monkeypatch, notes_service, "list_all_notes")
    download = in_thread(lambda: use(migrated_engine, owner, ticket))
    try:
        assert reached.wait(timeout=30)
        # The ticket expires while its download is running, so it is due for removal.
        with Session(migrated_engine) as session:
            while session.scalar(select(func.clock_timestamp())) <= row.expires_at:
                time.sleep(0.05)
            session.execute(text("set local lock_timeout = '5s'"))
            finished = exports_service.issue_person_ticket(session, owner, person)
            assert finished is not None
    finally:
        release.set()
    assert download() is True


# --- the table -------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("changes", "sqlstate"),
    [
        ({}, None),
        ({"scope": "archive"}, "23514"),
        ({"scope": "archive", "person_id": None}, None),
        ({"person_id": None}, "23514"),
        ({"scope": "synthetic"}, "23514"),
        ({"token_hash": b"short"}, "23514"),
        ({"expires_at": WRITTEN}, "23514"),
        ({"owner_id": uuid.uuid4()}, "23503"),
        ({"person_id": uuid.uuid4()}, "23503"),
    ],
)
def test_the_database_accepts_only_a_valid_ticket(
    migrated_engine: Engine, owner: uuid.UUID, changes: dict[str, Any], sqlstate: str | None
) -> None:
    values = {
        "token_hash": bytes(32),
        "owner_id": owner,
        "scope": "person",
        "person_id": add_person(migrated_engine, owner),
        "created_at": WRITTEN,
        "expires_at": WRITTEN + timedelta(minutes=2),
        **changes,
    }
    with Session(migrated_engine) as session:
        if sqlstate is None:
            session.execute(insert(ExportTicket).values(values))
            return  # Not committed.
        with pytest.raises(IntegrityError) as caught:
            session.execute(insert(ExportTicket).values(values))
    assert getattr(caught.value.orig, "sqlstate", None) == sqlstate
