"""Exporting the whole archive: permission, size, file, ticket and records (issue #112, ADR-005).

What an export of one person shares with this is tested in `test_exports_api.py`. These tests
commit, because what is saved at each step is the point. Every test uses its own synthetic
owners, whose rows are removed afterwards.
"""

import inspect
import io
import json
import re
import threading
import uuid
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, date, datetime, timedelta
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, delete, func, insert, select, update
from sqlalchemy.orm import Session

from app.core.errors import AppError, ErrorCode
from app.core.logging import configure_logging
from app.db.session import get_session
from app.main import create_app
from app.models import AuditRecord, ExportTicket, Note, Person, Reauthentication
from app.schemas.exports import ExportFile
from app.services import exports as exports_service
from app.services import notes as notes_service
from app.services import people as people_service
from app.services.audit import AuditEvent
from tests import auth_support as a
from tests.test_exports_api import (
    DOWNLOAD,
    EXPORTS,
    SECRET,
    UNKNOWN_TICKET,
    WRITTEN,
    add_person,
    break_audit_for,
    expire_tickets,
    post,
    redeem,
    ticket_for,
    tickets,
)


@pytest.fixture
def owners(migrated_engine: Engine) -> Iterator[tuple[uuid.UUID, uuid.UUID]]:
    ids = (uuid.uuid4(), uuid.uuid4())
    yield ids
    with Session(migrated_engine) as session:
        # Notes go with their person; a ticket for the archive has no person to go with.
        for model in (AuditRecord, ExportTicket, Reauthentication, Person):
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


def allow(engine: Engine, owner_id: uuid.UUID) -> None:
    """Give a permission, as `test_reauthentication_api.py` shows a new sign-in does."""
    now = datetime.now(UTC)
    with Session(engine) as session:
        session.execute(
            insert(Reauthentication).values(
                session_id=uuid.uuid4(),
                owner_id=owner_id,
                purpose="archive_export",
                created_at=now,
                expires_at=now + timedelta(minutes=5),
            )
        )
        session.commit()


def unused_permissions(engine: Engine, owner_id: uuid.UUID) -> int:
    query = select(func.count()).where(
        Reauthentication.owner_id == owner_id, Reauthentication.consumed_at.is_(None)
    )
    with Session(engine) as session:
        return session.scalar(query) or 0


def ask(client: TestClient, owner_id: uuid.UUID):
    return post(client, owner_id, EXPORTS, {"scope": "archive"})


def archive_ticket(engine: Engine, client: TestClient, owner_id: uuid.UUID) -> str:
    allow(engine, owner_id)
    response = ask(client, owner_id)
    assert response.status_code == 201, response.text
    return response.json()["ticket"]


def download(client: TestClient, owner_id: uuid.UUID, ticket: str):
    return post(client, owner_id, DOWNLOAD, {"scope": "archive", "ticket": ticket})


def audit(engine: Engine, owner_id: uuid.UUID) -> list[str]:
    """The outcomes of the owner's records of full exports, oldest first."""
    query = (
        select(AuditRecord.outcome, AuditRecord.person_id)
        .where(AuditRecord.owner_id == owner_id, AuditRecord.event_type == "export.archive")
        .order_by(AuditRecord.occurred_at)
    )
    with Session(engine) as session:
        rows = session.execute(query).all()
    assert all(row.person_id is None for row in rows)
    return [row.outcome for row in rows]


# --- the file --------------------------------------------------------------------------------


def test_the_file_has_exactly_the_approved_content(
    migrated_engine: Engine, client: TestClient, owner: uuid.UUID, other_owner: uuid.UUID
) -> None:
    add_person(migrated_engine, owner, "zed", created_at=WRITTEN, updated_at=WRITTEN)
    add_person(
        migrated_engine,
        owner,
        "Sample Pérson",
        notes=("first", 'second\nline "quoted" \\n', "third 🎂"),
        birthday=date(1990, 5, 4),
        timezone="Africa/Lagos",
        interests=["synthetic interest"],
        preferences=["synthetic preference"],
        created_at=WRITTEN,
        updated_at=WRITTEN + timedelta(days=1),
    )
    add_person(migrated_engine, other_owner, "A Stranger", notes=("not this one",))
    before = datetime.now(UTC)

    response = download(client, owner, archive_ticket(migrated_engine, client, owner))

    assert response.status_code == 200
    assert response.headers["Content-Type"] == "application/json"
    assert response.headers["Cache-Control"] == "no-store"
    assert re.fullmatch(
        r'attachment; filename="relationship-archive-full-export-\d{4}-\d{2}-\d{2}\.json"',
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
        "scope": "archive",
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
                        ('second\nline "quoted" \\n', "2026-12-01T09:01:00Z"),
                        ("first", "2026-12-01T09:00:00Z"),
                    )
                ],
            },
            {
                "display_name": "zed",
                "birthday": None,
                "timezone": None,
                "interests": [],
                "preferences": [],
                "created_at": "2026-12-01T09:00:00Z",
                "updated_at": "2026-12-01T09:00:00Z",
                "notes": [],
            },
        ],
    }
    # Building the file in pieces gives the same bytes as building it at once.
    whole = ExportFile.model_validate_json(response.content)
    assert response.content == whole.model_dump_json(indent=2).encode()


def test_an_empty_archive_gives_a_valid_file(
    migrated_engine: Engine, client: TestClient, owner: uuid.UUID
) -> None:
    response = download(client, owner, archive_ticket(migrated_engine, client, owner))

    assert response.status_code == 200
    assert response.json()["people"] == []
    whole = ExportFile.model_validate_json(response.content)
    assert response.content == whole.model_dump_json(indent=2).encode()


def test_everyone_and_every_note_is_there_in_the_order_of_the_screens(
    migrated_engine: Engine, client: TestClient, owner: uuid.UUID
) -> None:
    """More rows than are read at a time, with equal names and equal times."""
    for index, name in enumerate(["same", "Same", "same", "Émile", "éric", "Zoe", "adam", "_x"]):
        person = add_person(migrated_engine, owner, name, notes=(f"{index} alone",))
        with Session(migrated_engine) as session:
            session.execute(
                insert(Note),
                [
                    {
                        "id": uuid.uuid4(),
                        "owner_id": owner,
                        "person_id": person,
                        "content": f"{index} {n}",
                        "created_at": WRITTEN,
                        "updated_at": WRITTEN,
                    }
                    for n in range(99)
                ],
            )
            session.commit()
    with Session(migrated_engine) as session:
        expected = [
            (
                person.display_name,
                [n.content for n in notes_service.list_all_notes(session, owner, person.id)],
            )
            for person in people_service.list_people(session, owner)
        ]

    people = download(client, owner, archive_ticket(migrated_engine, client, owner)).json()[
        "people"
    ]

    assert [(p["display_name"], [n["content"] for n in p["notes"]]) for p in people] == expected
    assert sum(len(p["notes"]) for p in people) == 800


def test_the_file_holds_no_identifiers(
    migrated_engine: Engine, client: TestClient, owner: uuid.UUID
) -> None:
    person = add_person(migrated_engine, owner, notes=("synthetic",))
    with Session(migrated_engine) as session:
        note = session.scalars(select(Note.id).where(Note.owner_id == owner)).one()
    ticket = archive_ticket(migrated_engine, client, owner)

    text_of_file = download(client, owner, ticket).text

    for value in (owner, person, note):
        assert str(value) not in text_of_file and value.hex not in text_of_file
    assert ticket not in text_of_file
    assert set(re.findall(r'"(\w+)":', text_of_file)) == {
        *("format", "format_version", "scope", "exported_at", "people", "display_name"),
        *("birthday", "timezone", "interests", "preferences", "created_at", "updated_at"),
        *("notes", "content"),
    }


def test_a_change_made_while_the_file_is_built_is_not_in_it(
    migrated_engine: Engine, owner: uuid.UUID, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(notes_service, "_ROWS_AT_A_TIME", 1)
    first = add_person(migrated_engine, owner, "a", notes=("one",))
    last = add_person(migrated_engine, owner, "z", notes=("two", "three"))

    with Session(migrated_engine) as session:
        rows = notes_service.stream_archive(session, owner)
        read = [next(rows)]
        with Session(migrated_engine) as other:
            notes_service.create_note(other, owner, first, "added")
            people_service.delete_person(other, owner, last)
        add_person(migrated_engine, owner, "m", notes=("new",))
        read += rows

    assert [row.display_name or row.content for row in read] == ["a", "one", "z", "three", "two"]


# --- permission ------------------------------------------------------------------------------


def test_a_permission_is_required_and_gives_one_ticket(
    migrated_engine: Engine, client: TestClient, owner: uuid.UUID, other_owner: uuid.UUID
) -> None:
    allow(migrated_engine, other_owner)
    without = ask(client, owner)
    allow(migrated_engine, owner)
    given = ask(client, owner)
    again = ask(client, owner)

    assert [r.status_code for r in (without, given, again)] == [403, 201, 403]
    assert without.json()["error"]["code"] == "forbidden"
    assert given.headers["Cache-Control"] == "no-store"
    assert set(given.json()) == {"ticket", "expires_at"}
    (row,) = tickets(migrated_engine, owner)
    assert (row.scope, row.person_id, row.consumed_at) == ("archive", None, None)
    assert row.expires_at - row.created_at == timedelta(minutes=2)
    assert audit(migrated_engine, owner) == ["refused", "issued", "refused"]
    assert unused_permissions(migrated_engine, other_owner) == 1


def test_an_expired_permission_is_refused(
    migrated_engine: Engine, client: TestClient, owner: uuid.UUID
) -> None:
    allow(migrated_engine, owner)
    with Session(migrated_engine) as session:
        session.execute(
            update(Reauthentication)
            .where(Reauthentication.owner_id == owner)
            .values(created_at=WRITTEN, expires_at=WRITTEN + timedelta(minutes=5))
        )
        session.commit()

    assert ask(client, owner).status_code == 403
    assert tickets(migrated_engine, owner) == []


def test_one_permission_gives_one_ticket_to_simultaneous_requests(
    migrated_engine: Engine, owner: uuid.UUID
) -> None:
    for _ in range(10):
        allow(migrated_engine, owner)
        barrier = threading.Barrier(8)

        def attempt(_: int, barrier: threading.Barrier = barrier) -> bool:
            with Session(migrated_engine) as session:
                barrier.wait(timeout=30)
                try:
                    exports_service.issue_archive_ticket(session, owner)
                except AppError as error:
                    assert error.code is ErrorCode.FORBIDDEN
                    return False
                return True

        with ThreadPoolExecutor(8) as pool:
            assert sum(pool.map(attempt, range(8))) == 1


def test_exporting_one_person_neither_needs_nor_uses_a_permission(
    migrated_engine: Engine, client: TestClient, owner: uuid.UUID
) -> None:
    person = add_person(migrated_engine, owner)
    allow(migrated_engine, owner)

    assert redeem(client, owner, ticket_for(client, owner, person)).status_code == 200

    assert unused_permissions(migrated_engine, owner) == 1
    assert audit(migrated_engine, owner) == []


# --- the ticket ------------------------------------------------------------------------------


def test_every_unusable_ticket_gets_the_same_answer_and_is_recorded(
    migrated_engine: Engine, client: TestClient, owner: uuid.UUID, other_owner: uuid.UUID
) -> None:
    person = add_person(migrated_engine, owner)
    theirs = archive_ticket(migrated_engine, client, other_owner)
    used = archive_ticket(migrated_engine, client, owner)
    assert download(client, owner, used).status_code == 200
    for_person = ticket_for(client, owner, person)
    answers = [download(client, owner, t) for t in (UNKNOWN_TICKET, theirs, used, for_person)]
    expired = archive_ticket(migrated_engine, client, owner)
    expire_tickets(migrated_engine, owner)
    answers.append(download(client, owner, expired))

    assert [answer.status_code for answer in answers] == [404] * 5
    errors = [answer.json()["error"] for answer in answers]
    assert {(error["code"], error["message"]) for error in errors} == {
        ("not_found", "The requested resource was not found.")
    }
    assert audit(migrated_engine, owner) == [
        *("issued", "downloaded"),
        *["refused"] * 4,
        *("issued", "refused"),
    ]
    assert download(client, other_owner, theirs).status_code == 200


def test_each_kind_of_ticket_is_refused_for_the_other_and_still_works_for_its_own(
    migrated_engine: Engine, client: TestClient, owner: uuid.UUID
) -> None:
    for_person = ticket_for(client, owner, add_person(migrated_engine, owner))
    for_archive = archive_ticket(migrated_engine, client, owner)

    assert download(client, owner, for_person).status_code == 404
    assert redeem(client, owner, for_archive).status_code == 404

    assert redeem(client, owner, for_person).status_code == 200
    assert download(client, owner, for_archive).status_code == 200


def test_a_ticket_used_many_times_at_once_works_once(
    migrated_engine: Engine, client: TestClient, owner: uuid.UUID
) -> None:
    for _ in range(10):
        ticket = archive_ticket(migrated_engine, client, owner)
        barrier = threading.Barrier(8)

        def attempt(_: int, ticket: str = ticket, barrier: threading.Barrier = barrier) -> bool:
            with Session(migrated_engine) as session:
                barrier.wait(timeout=30)
                return exports_service.redeem_archive_ticket(session, owner, ticket) is not None

        with ThreadPoolExecutor(8) as pool:
            assert sum(pool.map(attempt, range(8))) == 1


def test_asking_again_removes_the_used_tickets(
    migrated_engine: Engine, client: TestClient, owner: uuid.UUID
) -> None:
    download(client, owner, archive_ticket(migrated_engine, client, owner))

    archive_ticket(migrated_engine, client, owner)

    (row,) = tickets(migrated_engine, owner)
    assert row.consumed_at is None


# --- the size --------------------------------------------------------------------------------


def size_of_file(engine: Engine, client: TestClient, owner_id: uuid.UUID) -> int:
    return len(download(client, owner_id, archive_ticket(engine, client, owner_id)).content)


def limit_to(monkeypatch: pytest.MonkeyPatch, size: int) -> None:
    monkeypatch.setattr(exports_service, "MAX_ARCHIVE_BYTES", size)


def test_the_limit_is_50_megabytes() -> None:
    assert exports_service.MAX_ARCHIVE_BYTES == 50_000_000


def test_a_file_of_exactly_the_limit_is_allowed(
    migrated_engine: Engine, client: TestClient, owner: uuid.UUID, monkeypatch: pytest.MonkeyPatch
) -> None:
    add_person(migrated_engine, owner, notes=("é" * 50,))
    monkeypatch.setattr(exports_service, "datetime", FixedClock)
    size = size_of_file(migrated_engine, client, owner)

    limit_to(monkeypatch, size)
    assert size_of_file(migrated_engine, client, owner) == size
    limit_to(monkeypatch, size - 1)
    allow(migrated_engine, owner)
    assert ask(client, owner).status_code == 413


class FixedClock(datetime):
    """The time in the file has more or fewer digits, and that must not change its size here."""

    @classmethod
    def now(cls, tz: Any = None) -> datetime:
        return WRITTEN


def test_an_archive_that_is_too_large_uses_no_permission_and_gives_no_ticket(
    migrated_engine: Engine, client: TestClient, owner: uuid.UUID, monkeypatch: pytest.MonkeyPatch
) -> None:
    person = add_person(migrated_engine, owner, notes=(SECRET,) * 300)
    allow(migrated_engine, owner)
    limit_to(monkeypatch, 10_000)

    response = ask(client, owner)

    assert response.status_code == 413
    error = response.json()["error"]
    assert (error["code"], error["message"]) == (
        "too_large",
        "There is too much data for one file.",
    )
    assert unused_permissions(migrated_engine, owner) == 1
    assert tickets(migrated_engine, owner) == []
    assert audit(migrated_engine, owner) == ["refused"]
    # The limit is not for one person, and the same permission works once there is less data.
    assert redeem(client, owner, ticket_for(client, owner, person)).status_code == 200
    monkeypatch.undo()
    assert ask(client, owner).status_code == 201


def test_the_size_is_not_measured_without_a_permission(
    client: TestClient, owner: uuid.UUID, monkeypatch: pytest.MonkeyPatch
) -> None:
    def unexpected(*_: object) -> None:
        raise AssertionError("the archive was read")

    monkeypatch.setattr(notes_service, "stream_archive", unexpected)

    assert ask(client, owner).status_code == 403


def test_an_archive_that_has_grown_too_large_is_refused_and_the_ticket_kept(
    migrated_engine: Engine, client: TestClient, owner: uuid.UUID, monkeypatch: pytest.MonkeyPatch
) -> None:
    ticket = archive_ticket(migrated_engine, client, owner)
    add_person(migrated_engine, owner, notes=(SECRET,) * 300)
    limit_to(monkeypatch, 10_000)

    response = download(client, owner, ticket)

    assert response.status_code == 413
    assert SECRET not in response.text
    assert audit(migrated_engine, owner) == ["issued", "refused"]
    monkeypatch.undo()
    assert download(client, owner, ticket).status_code == 200


# --- failures --------------------------------------------------------------------------------


def test_no_ticket_is_given_if_issued_cannot_be_recorded(
    migrated_engine: Engine, client: TestClient, owner: uuid.UUID, monkeypatch: pytest.MonkeyPatch
) -> None:
    allow(migrated_engine, owner)
    break_audit_for(monkeypatch, AuditEvent.ARCHIVE_EXPORT_ISSUED)

    assert ask(client, owner).status_code == 503

    assert tickets(migrated_engine, owner) == []
    assert unused_permissions(migrated_engine, owner) == 1


def test_no_file_is_given_if_downloaded_cannot_be_recorded(
    migrated_engine: Engine, client: TestClient, owner: uuid.UUID, monkeypatch: pytest.MonkeyPatch
) -> None:
    add_person(migrated_engine, owner)
    ticket = archive_ticket(migrated_engine, client, owner)
    break_audit_for(monkeypatch, AuditEvent.ARCHIVE_EXPORT_DOWNLOADED)

    response = download(client, owner, ticket)

    assert response.status_code == 503
    assert SECRET not in response.text
    monkeypatch.undo()
    assert download(client, owner, ticket).status_code == 200


def test_a_refusal_that_cannot_be_recorded_is_unavailable(
    migrated_engine: Engine, client: TestClient, owner: uuid.UUID, monkeypatch: pytest.MonkeyPatch
) -> None:
    break_audit_for(monkeypatch, AuditEvent.ARCHIVE_EXPORT_REFUSED)
    answers = [ask(client, owner), download(client, owner, UNKNOWN_TICKET)]
    allow(migrated_engine, owner)
    limit_to(monkeypatch, 10)
    answers.append(ask(client, owner))

    assert [answer.status_code for answer in answers] == [503] * 3


def fail_on_second_note(monkeypatch: pytest.MonkeyPatch) -> None:
    original = exports_service.ExportedNote.model_validate
    done: list[object] = []

    def broken(note: Any) -> Any:
        if len(done) % 2:
            done.append(note)
            raise ValueError(SECRET)
        done.append(note)
        return original(note)

    monkeypatch.setattr(exports_service.ExportedNote, "model_validate", broken)


@pytest.mark.parametrize("problem", ["a failure", "too large"])
def test_the_database_cursor_is_closed_at_once_when_building_stops_early(
    migrated_engine: Engine, owner: uuid.UUID, monkeypatch: pytest.MonkeyPatch, problem: str
) -> None:
    """Otherwise Python may close it later, during another request on the same connection."""
    add_person(migrated_engine, owner, notes=(SECRET,) * 300)
    opened = []
    original = notes_service.stream_archive

    def stream(*args: Any) -> Any:
        opened.append(original(*args))
        return opened[-1]

    monkeypatch.setattr(notes_service, "stream_archive", stream)
    if problem == "a failure":
        fail_on_second_note(monkeypatch)
    else:
        limit_to(monkeypatch, 1_000)
    allow(migrated_engine, owner)

    with Session(migrated_engine) as session:
        # `caught` keeps the traceback, and with it every frame that was running.
        with pytest.raises((ValueError, AppError)) as caught:
            exports_service.issue_archive_ticket(session, owner)
        assert [inspect.getgeneratorstate(rows) for rows in opened] == [inspect.GEN_CLOSED]
        assert caught.value is not None


def test_a_failure_part_of_the_way_through_keeps_the_permission_and_the_ticket(
    migrated_engine: Engine,
    client: TestClient,
    log_stream: io.StringIO,
    owner: uuid.UUID,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    person = add_person(migrated_engine, owner, notes=(SECRET,) * 3)
    ticket = archive_ticket(migrated_engine, client, owner)
    allow(migrated_engine, owner)
    fail_on_second_note(monkeypatch)
    answers = [ask(client, owner), download(client, owner, ticket)]

    assert [answer.status_code for answer in answers] == [500, 500]
    for value in (SECRET, ticket, str(owner), str(person)):
        assert value not in answers[0].text + answers[1].text
        assert value not in log_stream.getvalue()
    assert audit(migrated_engine, owner) == ["issued"]
    monkeypatch.undo()
    assert download(client, owner, ticket).status_code == 200
    assert ask(client, owner).status_code == 201
