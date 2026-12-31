"""Permission for one sensitive action, given for a new password sign-in (ADR-005, decision 4).

This is the only module that queries `Reauthentication`. No token is stored or logged.
"""

import logging
import time
import uuid
from datetime import datetime, timedelta
from enum import StrEnum

from sqlalchemy import Text, Uuid, delete, func, literal, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app.core.auth import LEEWAY_SECONDS, SignIn
from app.models.reauthentication import Reauthentication
from app.schemas.reauthentication import Purpose
from app.services.audit import AuditEvent, record_event

logger = logging.getLogger("app.auth")

PASSWORD_WINDOW = timedelta(minutes=2)
# Must stay longer than the window plus the leeway. A sign-in is remembered for this long, and
# by the time it is forgotten it must be too old to be accepted again.
PERMISSION_LIFETIME = timedelta(minutes=5)


class Refusal(StrEnum):
    """Why a sign-in was refused. Fixed words, for the log only: the client is not told."""

    INVALID_TOKEN = "invalid_token"
    OTHER_USER = "other_user"
    NO_SESSION = "no_session"
    SAME_SESSION = "same_session"
    NO_PASSWORD = "no_password"
    NOT_RECENT = "not_recent"
    ALREADY_ACCEPTED = "already_accepted"


def _is_recent(moment: float, now: float) -> bool:
    return now - PASSWORD_WINDOW.total_seconds() <= moment <= now + LEEWAY_SECONDS


def _problem(current: SignIn, new: SignIn, now: float) -> Refusal | None:
    if new.user_id != current.user_id:
        return Refusal.OTHER_USER
    if new.session_id is None or current.session_id is None:
        return Refusal.NO_SESSION
    if new.session_id == current.session_id:
        # Otherwise a stolen token would do, without the password, just after a normal sign-in.
        return Refusal.SAME_SESSION
    if new.password_at is None:
        return Refusal.NO_PASSWORD
    # A refresh gives a new `issued_at` but keeps `password_at`, so the second is the real test.
    if new.issued_at is None or not _is_recent(new.issued_at, now):
        return Refusal.NOT_RECENT
    if not _is_recent(new.password_at, now):
        return Refusal.NOT_RECENT
    return None


def give_permission(
    session: Session, current: SignIn, new: SignIn | None, purpose: Purpose
) -> datetime | None:
    """Accept a new sign-in and return when its permission expires, or record a refusal.

    `current` is the request's own verified token. `new` is the verified token of the new
    sign-in, or None if it was not valid.
    """
    refusal = Refusal.INVALID_TOKEN if new is None else _problem(current, new, time.time())
    if new is not None and refusal is None:
        expires_at = _save(session, new, purpose)
        if expires_at is not None:
            _remove_expired(session, current.user_id)
            record_event(session, current.user_id, AuditEvent.REAUTHENTICATION_ACCEPTED)
            session.commit()
            return expires_at
        refusal = Refusal.ALREADY_ACCEPTED
    record_event(session, current.user_id, AuditEvent.REAUTHENTICATION_REFUSED)
    session.commit()
    event = f"reauthentication_refused_{refusal}"
    logger.warning(event, extra={"event": event})
    return None


def _save(session: Session, new: SignIn, purpose: Purpose) -> datetime | None:
    """Save the permission, or return None if this sign-in was accepted before."""
    # One reading of the database's clock, so the lifetime is exact.
    clock = select(func.clock_timestamp().label("now")).subquery()
    statement = (
        insert(Reauthentication)
        .from_select(
            ["session_id", "owner_id", "purpose", "created_at", "expires_at"],
            select(
                literal(new.session_id, Uuid()),
                literal(new.user_id, Uuid()),
                literal(purpose.value, Text()),
                clock.c.now,
                clock.c.now + PERMISSION_LIFETIME,
            ),
        )
        # Also decides between simultaneous requests: the later one waits, then does nothing.
        .on_conflict_do_nothing(index_elements=[Reauthentication.session_id])
        .returning(Reauthentication.expires_at)
    )
    return session.scalar(statement)


def _remove_expired(session: Session, owner_id: uuid.UUID) -> None:
    """Delete the owner's expired permissions. Skips any that another request is using."""
    expired = (
        select(Reauthentication.session_id)
        .where(
            Reauthentication.owner_id == owner_id,
            Reauthentication.expires_at <= func.clock_timestamp(),
        )
        .with_for_update(skip_locked=True)
    )
    session.execute(
        delete(Reauthentication)
        .where(Reauthentication.owner_id == owner_id, Reauthentication.session_id.in_(expired))
        .execution_options(synchronize_session=False)
    )


def use_permission(session: Session, owner_id: uuid.UUID, purpose: Purpose) -> bool:
    """Use up one of the owner's permissions for this purpose, or return False if there is none.

    **It does not commit.** The caller commits it together with the action, so that a failed
    action leaves the permission unused. A permission that another request is using at this
    moment counts as used.
    """
    usable = (
        select(Reauthentication.session_id)
        .where(
            Reauthentication.owner_id == owner_id,
            Reauthentication.purpose == purpose.value,
            Reauthentication.consumed_at.is_(None),
            Reauthentication.expires_at > func.clock_timestamp(),
        )
        .order_by(Reauthentication.expires_at)
        .limit(1)
        .with_for_update(skip_locked=True)
    )
    session_id = session.scalar(usable)
    if session_id is None:
        return False
    # The row is locked by the statement above until the caller's transaction ends.
    session.execute(
        update(Reauthentication)
        .where(Reauthentication.session_id == session_id, Reauthentication.owner_id == owner_id)
        .values(consumed_at=func.clock_timestamp())
        .execution_options(synchronize_session=False)
    )
    return True
