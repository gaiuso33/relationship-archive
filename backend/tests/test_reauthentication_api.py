"""Re-authentication: which sign-ins are accepted, and what they allow (issue #109, ADR-005).

These tests commit, because what is saved at each step is the point. Every test uses its own
synthetic owners, whose rows are removed afterwards. Tokens are signed with a generated key.
"""

import io
import threading
import time
import uuid
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, delete, insert, select, text, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.auth import LEEWAY_SECONDS
from app.core.errors import AppError, ErrorCode
from app.core.logging import configure_logging
from app.db.session import get_session
from app.main import API_V1_PREFIX, create_app
from app.models import AuditRecord, Reauthentication
from app.schemas.reauthentication import Purpose
from app.services import reauthentication as service
from app.services.audit import AuditEvent, record_event
from tests import auth_support as a
from tests.concurrency_support import in_thread, wait_until_blocked

URL = f"{API_V1_PREFIX}/reauthentication"
WRITTEN = datetime(2026, 12, 1, 9, 0, tzinfo=UTC)
ACCEPTED = "accepted"
REFUSED = "refused"


@pytest.fixture
def owners(migrated_engine: Engine) -> Iterator[tuple[uuid.UUID, uuid.UUID]]:
    ids = (uuid.uuid4(), uuid.uuid4())
    yield ids
    with Session(migrated_engine) as session:
        for model in (AuditRecord, Reauthentication):
            session.execute(delete(model).where(model.owner_id.in_(ids)))
        session.commit()


@pytest.fixture
def owner(owners: tuple[uuid.UUID, uuid.UUID]) -> uuid.UUID:
    return owners[0]


@pytest.fixture
def other_owner(owners: tuple[uuid.UUID, uuid.UUID]) -> uuid.UUID:
    return owners[1]


@pytest.fixture
def keys() -> a.FakeKeys:
    return a.FakeKeys({a.KID: a.EC_KEY.public_key()})


@pytest.fixture
def client(migrated_engine: Engine, log_stream: io.StringIO, keys: a.FakeKeys) -> TestClient:
    settings = a.auth_settings(log_level="DEBUG", log_format="json")
    application = create_app(settings, keys)
    configure_logging(settings, log_stream)

    def session() -> Iterator[Session]:
        with Session(migrated_engine, expire_on_commit=False) as opened:
            yield opened

    application.dependency_overrides[get_session] = session
    return TestClient(application, raise_server_exceptions=False)


def password(at: float) -> dict[str, Any]:
    return {"method": "password", "timestamp": at}


def token(owner_id: uuid.UUID, *, age: float = 0, **claims: Any) -> str:
    """A token from a password sign-in `age` seconds ago, in a session of its own."""
    at = int(time.time()) - age
    values = {"sub": str(owner_id), "iat": at, "amr": [password(at)], **claims}
    return a.make_token(a.valid_claims(**values))


def send(
    client: TestClient, owner_id: uuid.UUID, new: str, /, *, current: str | None = None, **body: Any
):
    # The request's own token is from an old sign-in, as it normally would be.
    current = current or token(owner_id, amr=[password(time.time() - 3600)])
    return client.post(
        URL,
        json={"access_token": new, "purpose": "archive_export", **body},
        headers={"Authorization": f"Bearer {current}"},
    )


def audit(engine: Engine, owner_id: uuid.UUID) -> list[str]:
    query = (
        select(AuditRecord.event_type, AuditRecord.outcome, AuditRecord.person_id)
        .where(AuditRecord.owner_id == owner_id)
        .order_by(AuditRecord.occurred_at)
    )
    with Session(engine) as session:
        rows = session.execute(query).all()
    assert all((row.event_type, row.person_id) == ("reauthentication", None) for row in rows)
    return [row.outcome for row in rows]


def permissions(engine: Engine, owner_id: uuid.UUID) -> list[Reauthentication]:
    query = select(Reauthentication).where(Reauthentication.owner_id == owner_id)
    with Session(engine) as session:
        return list(session.scalars(query))


def expire(engine: Engine, owner_id: uuid.UUID) -> None:
    with Session(engine) as session:
        session.execute(
            update(Reauthentication)
            .where(Reauthentication.owner_id == owner_id)
            .values(
                created_at=Reauthentication.created_at - timedelta(minutes=5),
                expires_at=Reauthentication.expires_at - timedelta(minutes=5),
            )
        )
        session.commit()


def use(engine: Engine, owner_id: uuid.UUID) -> bool:
    with Session(engine) as session:
        used = service.use_permission(session, owner_id, Purpose.ARCHIVE_EXPORT)
        session.commit()
        return used


# --- accepting -------------------------------------------------------------------------------


def test_a_new_password_sign_in_is_accepted_for_five_minutes(
    migrated_engine: Engine, client: TestClient, owner: uuid.UUID
) -> None:
    session_id = uuid.uuid4()

    response = send(client, owner, token(owner, session_id=str(session_id)))

    assert response.status_code == 201
    assert response.headers["Cache-Control"] == "no-store"
    assert set(response.json()) == {"expires_at"}
    (row,) = permissions(migrated_engine, owner)
    assert row.session_id == session_id
    assert row.expires_at - row.created_at == timedelta(minutes=5)
    assert datetime.fromisoformat(response.json()["expires_at"]) == row.expires_at
    assert (row.purpose, row.consumed_at) == ("archive_export", None)
    assert audit(migrated_engine, owner) == [ACCEPTED]


@pytest.mark.parametrize("age", [110, -20])
def test_a_time_inside_the_window_is_accepted(
    client: TestClient, owner: uuid.UUID, age: int
) -> None:
    assert send(client, owner, token(owner, age=age)).status_code == 201


def test_another_method_beside_the_password_is_accepted(
    client: TestClient, owner: uuid.UUID
) -> None:
    methods = [{"method": "totp", "timestamp": time.time()}, password(time.time())]

    assert send(client, owner, token(owner, amr=methods)).status_code == 201


# --- refusing --------------------------------------------------------------------------------


def refused_tokens() -> dict[str, Any]:
    """What makes a new token unacceptable: claims to change, given the time now."""
    return {
        "password too old": lambda now: {"amr": [password(now - 130)]},
        "refreshed token of an old sign-in": lambda now: {"amr": [password(now - 3600)]},
        "issued too long ago": lambda now: {"iat": now - 130},
        "password in the future": lambda now: {"amr": [password(now + 60)]},
        "issued in the future": lambda now: {"iat": now + 60},
        "no issue time": lambda now: {"iat": a.MISSING},
        "no methods": lambda now: {"amr": a.MISSING},
        "methods of the wrong type": lambda now: {"amr": "password"},
        "entries of the wrong type": lambda now: {"amr": ["password"]},
        "another method only": lambda now: {"amr": [{"method": "otp", "timestamp": now}]},
        "two password entries": lambda now: {"amr": [password(now), password(now)]},
        "password without a time": lambda now: {"amr": [{"method": "password"}]},
        "password time as text": lambda now: {"amr": [password(str(now))]},
        "password time as true": lambda now: {"amr": [password(True)]},
        "password time not a number": lambda now: {"amr": [password(float("nan"))]},
        "password time enormous": lambda now: {"amr": [password(10**400)]},
        "no session": lambda now: {"session_id": a.MISSING},
        "empty session": lambda now: {"session_id": ""},
        "session of the wrong type": lambda now: {"session_id": 5},
        "session not in the usual form": lambda now: {"session_id": uuid.uuid4().hex},
        "expired": lambda now: {"exp": now - 60},
        "wrong issuer": lambda now: {"iss": "https://elsewhere.example.invalid"},
        "anonymous": lambda now: {"is_anonymous": True},
    }


@pytest.mark.parametrize("case", list(refused_tokens()))
def test_an_unacceptable_sign_in_is_refused_and_recorded(
    migrated_engine: Engine, client: TestClient, owner: uuid.UUID, case: str
) -> None:
    changes = refused_tokens()[case](int(time.time()))

    response = send(client, owner, token(owner, **changes))

    assert response.status_code == 403
    error = response.json()["error"]
    assert set(error) == {"code", "message", "request_id"}
    assert (error["code"], error["message"]) == (
        "forbidden",
        "You do not have access to this resource.",
    )
    assert permissions(migrated_engine, owner) == []
    assert audit(migrated_engine, owner) == [REFUSED]


@pytest.mark.parametrize("kind", ["not a token", "wrong key", "unknown key"])
def test_a_token_that_cannot_be_verified_is_refused(
    migrated_engine: Engine, client: TestClient, owner: uuid.UUID, kind: str
) -> None:
    now = int(time.time())
    claims = a.valid_claims(sub=str(owner), amr=[password(now)])
    new = {
        "not a token": "synthetic",
        "wrong key": a.make_token(claims, key=a.OTHER_EC_KEY),
        "unknown key": a.make_token(claims, headers={"kid": "synthetic-unknown"}),
    }[kind]

    assert send(client, owner, new).status_code == 403
    assert audit(migrated_engine, owner) == [REFUSED]


def test_another_users_sign_in_is_refused_and_recorded_for_the_caller(
    migrated_engine: Engine, client: TestClient, owner: uuid.UUID, other_owner: uuid.UUID
) -> None:
    assert send(client, owner, token(other_owner)).status_code == 403

    assert audit(migrated_engine, owner) == [REFUSED]
    assert audit(migrated_engine, other_owner) == []
    assert permissions(migrated_engine, owner) == permissions(migrated_engine, other_owner) == []


def test_the_requests_own_session_is_refused_even_just_after_signing_in(
    migrated_engine: Engine, client: TestClient, owner: uuid.UUID
) -> None:
    """Otherwise a stolen token would be enough, without the password."""
    session_id = str(uuid.uuid4())
    current = token(owner, session_id=session_id)

    assert send(client, owner, current, current=current).status_code == 403
    # The same session with another token, and written differently.
    again = token(owner, session_id=session_id.upper(), age=1)
    assert send(client, owner, again, current=current).status_code == 403

    assert permissions(migrated_engine, owner) == []


def test_a_request_whose_own_session_is_unknown_is_refused(
    client: TestClient, owner: uuid.UUID
) -> None:
    current = token(owner, session_id=a.MISSING)

    assert send(client, owner, token(owner), current=current).status_code == 403


def test_a_sign_in_is_accepted_only_once_even_after_its_permission_was_used(
    migrated_engine: Engine, client: TestClient, owner: uuid.UUID
) -> None:
    new = token(owner)
    assert send(client, owner, new).status_code == 201
    assert send(client, owner, new).status_code == 403
    assert use(migrated_engine, owner)
    # Another sign-in tidies up, and must not make the server forget the first one.
    assert send(client, owner, token(owner)).status_code == 201

    assert send(client, owner, new).status_code == 403

    assert audit(migrated_engine, owner) == [ACCEPTED, REFUSED, ACCEPTED, REFUSED]


def test_a_sign_in_is_remembered_for_longer_than_it_could_be_accepted() -> None:
    longest = service.PASSWORD_WINDOW + timedelta(seconds=LEEWAY_SECONDS)
    assert service.PERMISSION_LIFETIME >= longest + timedelta(minutes=2)
    assert service.PASSWORD_WINDOW == timedelta(minutes=2)


@pytest.mark.parametrize(
    "body",
    [
        {"purpose": "account_deletion"},
        {"purpose": ""},
        {"access_token": ""},
        {"access_token": "x" * 4097},
        {"access_token": None},
        {"owner_id": "x"},
    ],
)
def test_a_malformed_request_is_invalid_and_not_recorded(
    migrated_engine: Engine, client: TestClient, owner: uuid.UUID, body: dict[str, Any]
) -> None:
    new = token(owner)

    response = send(client, owner, new, **body)

    assert response.status_code == 422
    assert new not in response.text and "x" * 20 not in response.text
    assert audit(migrated_engine, owner) == []


def test_the_requests_own_token_must_be_valid(
    migrated_engine: Engine, client: TestClient, owner: uuid.UUID
) -> None:
    body = {"access_token": token(owner), "purpose": "archive_export"}
    expired = token(owner, exp=int(time.time()) - 60)

    assert client.post(URL, json=body).status_code == 401
    assert send(client, owner, token(owner), current=expired).status_code == 401
    assert audit(migrated_engine, owner) == []


# --- failures and privacy --------------------------------------------------------------------


def test_unavailable_keys_are_not_a_refusal(
    migrated_engine: Engine,
    client: TestClient,
    keys: a.FakeKeys,
    owner: uuid.UUID,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    get_key = keys.get_key

    def only_the_first(kid: str) -> Any:
        keys.unavailable = len(keys.calls) >= 1
        return get_key(kid)

    monkeypatch.setattr(keys, "get_key", only_the_first)

    assert send(client, owner, token(owner)).status_code == 503

    assert len(keys.calls) == 2  # The request's own token was verified first.
    assert audit(migrated_engine, owner) == []


@pytest.mark.parametrize("failing", ["REAUTHENTICATION_ACCEPTED", "REAUTHENTICATION_REFUSED"])
def test_nothing_is_given_if_the_record_cannot_be_written(
    migrated_engine: Engine,
    client: TestClient,
    owner: uuid.UUID,
    monkeypatch: pytest.MonkeyPatch,
    failing: str,
) -> None:
    def record(session: Session, owner_id: uuid.UUID, event: AuditEvent) -> None:
        if event is AuditEvent[failing]:
            raise AppError(ErrorCode.SERVICE_UNAVAILABLE)
        record_event(session, owner_id, event)

    monkeypatch.setattr(service, "record_event", record)
    new = token(owner) if failing.endswith("ACCEPTED") else "synthetic"

    assert send(client, owner, new).status_code == 503

    assert permissions(migrated_engine, owner) == []
    assert audit(migrated_engine, owner) == []


def test_no_token_or_claim_is_answered_or_logged(
    client: TestClient, log_stream: io.StringIO, owner: uuid.UUID, other_owner: uuid.UUID
) -> None:
    session_id = uuid.uuid4()
    current = token(owner)
    new = token(owner, session_id=str(session_id))
    strangers = token(other_owner)
    answers = [
        send(client, owner, new, current=current),
        send(client, owner, new, current=current),
        send(client, owner, strangers, current=current),
        send(client, owner, new, current=current, purpose="synthetic"),
    ]

    assert [answer.status_code for answer in answers] == [201, 403, 403, 422]
    logs = log_stream.getvalue()
    assert URL in logs
    assert "reauthentication_refused_already_accepted" in logs
    assert "reauthentication_refused_other_user" in logs
    private = [current, new, strangers, a.SECRET_EMAIL, a.SECRET_NAME]
    for value in (owner, other_owner, session_id):
        private += [str(value), value.hex]
    for output in (logs, *(answer.text for answer in answers)):
        for value in private:
            assert value not in output


# --- using the permission --------------------------------------------------------------------


def test_a_permission_works_once_and_only_for_its_user(
    migrated_engine: Engine, client: TestClient, owner: uuid.UUID, other_owner: uuid.UUID
) -> None:
    assert not use(migrated_engine, owner)
    assert send(client, owner, token(owner)).status_code == 201

    assert not use(migrated_engine, other_owner)
    assert use(migrated_engine, owner)
    assert not use(migrated_engine, owner)


def test_one_use_takes_one_permission(
    migrated_engine: Engine, client: TestClient, owner: uuid.UUID
) -> None:
    for _ in range(2):
        assert send(client, owner, token(owner)).status_code == 201

    assert [use(migrated_engine, owner) for _ in range(3)] == [True, True, False]


def test_an_expired_permission_does_not_work(
    migrated_engine: Engine, client: TestClient, owner: uuid.UUID
) -> None:
    send(client, owner, token(owner))
    expire(migrated_engine, owner)

    assert not use(migrated_engine, owner)


def test_a_permission_for_another_purpose_does_not_work(
    migrated_engine: Engine, owner: uuid.UUID
) -> None:
    """The database allows one purpose today, so its rule is lifted inside this test only."""
    with Session(migrated_engine) as session:  # Never committed, so the rule is kept.
        session.execute(
            text(
                "alter table reauthentications drop constraint ck_reauthentications_purpose_allowed"
            )
        )
        session.execute(insert(Reauthentication).values(row(owner, purpose="account_deletion")))

        assert not service.use_permission(session, owner, Purpose.ARCHIVE_EXPORT)


def test_a_permission_can_still_be_used_if_the_action_fails(
    migrated_engine: Engine, client: TestClient, owner: uuid.UUID
) -> None:
    send(client, owner, token(owner))
    with Session(migrated_engine) as session:
        assert service.use_permission(session, owner, Purpose.ARCHIVE_EXPORT)
        session.rollback()

    assert use(migrated_engine, owner)


def test_a_new_sign_in_removes_only_the_owners_expired_permissions(
    migrated_engine: Engine, client: TestClient, owner: uuid.UUID, other_owner: uuid.UUID
) -> None:
    for who in (owner, other_owner):
        send(client, who, token(who))
        expire(migrated_engine, who)
    kept = {uuid.uuid4(), uuid.uuid4()}
    for session_id in kept:
        assert send(client, owner, token(owner, session_id=str(session_id))).status_code == 201

    assert {row.session_id for row in permissions(migrated_engine, owner)} == kept
    assert len(permissions(migrated_engine, other_owner)) == 1


# --- simultaneous requests -------------------------------------------------------------------


def test_the_same_sign_in_sent_many_times_at_once_is_accepted_once(
    migrated_engine: Engine, client: TestClient, owner: uuid.UUID
) -> None:
    for _ in range(5):
        new = token(owner)
        barrier = threading.Barrier(8)

        def attempt(_: int, new: str = new, barrier: threading.Barrier = barrier) -> int:
            barrier.wait(timeout=30)
            return send(client, owner, new).status_code

        with ThreadPoolExecutor(8) as pool:
            assert sorted(pool.map(attempt, range(8))) == [201] + [403] * 7

    assert audit(migrated_engine, owner).count(ACCEPTED) == 5


def test_a_second_request_waits_for_the_first_and_is_refused(
    migrated_engine: Engine,
    client: TestClient,
    owner: uuid.UUID,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    new = token(owner)
    reached, release = threading.Event(), threading.Event()
    remove_expired = service._remove_expired

    def hold(*args: Any) -> None:
        reached.set()
        assert release.wait(timeout=30)
        remove_expired(*args)

    monkeypatch.setattr(service, "_remove_expired", hold)
    first = in_thread(lambda: send(client, owner, new).status_code)
    try:
        assert reached.wait(timeout=30)
        second = in_thread(lambda: send(client, owner, new).status_code)
        wait_until_blocked(migrated_engine, "INSERT INTO reauthentications%")
    finally:
        release.set()

    assert (first(), second()) == (201, 403)


def test_a_permission_used_many_times_at_once_works_once(
    migrated_engine: Engine, client: TestClient, owner: uuid.UUID
) -> None:
    for _ in range(10):
        assert send(client, owner, token(owner)).status_code == 201
        barrier = threading.Barrier(8)

        def attempt(_: int, barrier: threading.Barrier = barrier) -> bool:
            barrier.wait(timeout=30)
            return use(migrated_engine, owner)

        with ThreadPoolExecutor(8) as pool:
            assert sum(pool.map(attempt, range(8))) == 1


# --- the table -------------------------------------------------------------------------------


def row(owner_id: uuid.UUID, **changes: Any) -> dict[str, Any]:
    now = datetime.now(UTC)
    return {
        "session_id": uuid.uuid4(),
        "owner_id": owner_id,
        "purpose": "archive_export",
        "created_at": now,
        "expires_at": now + timedelta(minutes=5),
        **changes,
    }


@pytest.mark.parametrize(
    ("changes", "constraint"),
    [
        ({}, None),
        ({"purpose": "account_deletion"}, "ck_reauthentications_purpose_allowed"),
        (
            {"created_at": WRITTEN, "expires_at": WRITTEN},
            "ck_reauthentications_expires_after_creation",
        ),
    ],
)
def test_the_database_accepts_only_a_valid_permission(
    migrated_engine: Engine, owner: uuid.UUID, changes: dict[str, Any], constraint: str | None
) -> None:
    with Session(migrated_engine) as session:
        statement = insert(Reauthentication).values(row(owner, **changes))
        if constraint is None:
            session.execute(statement)
            return  # Not committed.
        with pytest.raises(IntegrityError) as caught:
            session.execute(statement)
    assert constraint in str(caught.value.orig)
