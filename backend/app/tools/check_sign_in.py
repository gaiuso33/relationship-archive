"""Check how your Supabase project's tokens show a recent sign-in (docs/authentication.md).

Run it on your own machine, against a non-production project:

    python -m app.tools.check_sign_in

It asks for three access tokens with the input hidden, compares them in memory and says whether
the proposed re-authentication check would be safe
(docs/account-deletion-and-export-design.md). It prints only fixed sentences and lengths of time:
never a token, an identifier, an email or any other claim. It sends the tokens nowhere; it only
fetches the project's public signing keys.
"""

import getpass
import sys
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any
from uuid import UUID

import jwt

from app.core.auth import (
    AuthenticationFailed,
    JwksKeyProvider,
    KeyUnavailable,
    SigningKeyProvider,
    TokenVerifier,
)
from app.core.config import Settings, get_settings
from app.tools.check_token import KEY_FAILURE_MESSAGES

SUPPORTED, NOT_SUPPORTED, NOT_FINISHED = 0, 1, 2

MAX_ATTEMPTS = 3
# A new sign-in's token is issued at once, so its password time and issue time nearly agree.
SAME_MOMENT_SECONDS = 10
# The refresh must come clearly later than the sign-in, or an unchanged time would prove nothing.
MIN_GAP_SECONDS = 60


@dataclass(frozen=True)
class Facts:
    """What is compared. `repr` is never printed: it would show identifiers."""

    user_id: UUID
    session_id: str | None
    issued_at: float | None
    lifetime: int | None
    # The time of the password entry, or None unless there is exactly one with a usable time.
    password_at: float | None


class _Stop(Exception):
    """The check cannot be finished. The reason has already been printed."""


def _number(value: object) -> float | None:
    return value if isinstance(value, int | float) and not isinstance(value, bool) else None


def read_facts(token: str, verifier: TokenVerifier) -> Facts:
    """Verify the token exactly as the backend does, then read the claims to compare."""
    user = verifier.verify(token)
    claims = jwt.decode(token, options={"verify_signature": False})  # Verified on the line above.
    issued_at, expires_at = _number(claims.get("iat")), _number(claims.get("exp"))
    session_id, methods = claims.get("session_id"), claims.get("amr")
    passwords = [
        _number(entry.get("timestamp"))
        for entry in (methods if isinstance(methods, list) else [])
        if isinstance(entry, dict) and entry.get("method") == "password"
    ]
    return Facts(
        user_id=user.user_id,
        session_id=session_id if isinstance(session_id, str) and session_id else None,
        issued_at=issued_at,
        lifetime=int(expires_at - issued_at) if expires_at and issued_at else None,
        password_at=passwords[0] if len(passwords) == 1 else None,
    )


def run(
    settings: Settings,
    read_token: Callable[[str], str] = getpass.getpass,
    keys: SigningKeyProvider | None = None,
    out: Callable[[str], Any] = print,
) -> int:
    issuer, jwks_url = settings.supabase_issuer, settings.supabase_jwks_url
    if issuer is None or jwks_url is None:
        out("SUPABASE_URL is not set. Put your project URL in your local .env first.")
        return NOT_FINISHED
    verifier = TokenVerifier(
        keys or JwksKeyProvider(jwks_url, timeout=settings.supabase_jwks_timeout_seconds),
        issuer=issuer,
        audience=settings.supabase_jwt_audience,
    )
    out(f"Project: {settings.supabase_url}")
    out("Follow 'Checking how tokens show a recent sign-in' in docs/authentication.md.")
    try:
        return _check(_reader(verifier, read_token, out), out)
    except _Stop:
        return NOT_FINISHED


# Asks for one token, again if `problem` finds a mistake in it, and returns its facts.
Ask = Callable[[str, Callable[[Facts], str | None]], Facts]


def _reader(
    verifier: TokenVerifier, read_token: Callable[[str], str], out: Callable[[str], Any]
) -> Ask:
    def ask(step: str, problem: Callable[[Facts], str | None]) -> Facts:
        for _ in range(MAX_ATTEMPTS):
            token = read_token(f"{step}: paste the access token (input is hidden): ").strip()
            try:
                facts = read_facts(token, verifier)
            except AuthenticationFailed as exc:
                out(f"The backend would reject this token: {exc.reason.value}. Try again.")
                continue
            except KeyUnavailable as exc:
                out(KEY_FAILURE_MESSAGES[exc.category])
                raise _Stop from None
            mistake = problem(facts)
            if mistake is None:
                return facts
            out(mistake)
        out("Too many attempts. NOT FINISHED: nothing was concluded.")
        raise _Stop

    return ask


def _check(ask: Ask, out: Callable[[str], Any]) -> int:
    passed: list[bool] = []

    def report(question: str, answer: bool) -> None:
        passed.append(answer)
        out(f"  {'yes' if answer else 'NO '}  {question}")

    def first_mistake(facts: Facts) -> str | None:
        if facts.password_at is None or facts.issued_at is None:
            return None  # Reported below.
        if facts.issued_at - facts.password_at > SAME_MOMENT_SECONDS:
            return "This token is from a refresh. Sign out, sign in, and copy the token at once."
        return None

    first = ask("1 of 3, after signing in", first_mistake)
    lifetime = "unknown" if first.lifetime is None else f"{first.lifetime} seconds"
    out(f"  Token lifetime: {lifetime}")
    report("The token has a session identifier", first.session_id is not None)
    report("The token has exactly one password entry, with a time", first.password_at is not None)
    if first.session_id is None or first.password_at is None or first.issued_at is None:
        # Without these there is nothing to compare, whatever the other tokens hold.
        return _verdict(False, out)
    signed_in_at, issued_at = first.password_at, first.issued_at
    report("The password time is the time of the sign-in", _is_new_sign_in(first))

    def refresh_mistake(facts: Facts) -> str | None:
        if facts.user_id != first.user_id:
            return "This token belongs to a different user. Use the same user."
        if facts.issued_at is None or facts.issued_at <= issued_at:
            return "This token is not newer than the first. Refresh the session, then copy again."
        if facts.issued_at - issued_at < MIN_GAP_SECONDS:
            return "The refresh came too soon. Wait a minute, refresh again, then copy it again."
        if facts.session_id != first.session_id and _is_new_sign_in(facts):
            return (
                "This token looks like a new sign-in. Copy one from refreshing the first. "
                "If it did come from a refresh, stop here: the answer is NOT SUPPORTED."
            )
        return None

    refreshed = ask("2 of 3, after a refresh", refresh_mistake)
    report("A refresh keeps the same session", refreshed.session_id == first.session_id)
    report("A refresh keeps the password time", refreshed.password_at == signed_in_at)
    refreshed_at = refreshed.issued_at
    assert refreshed_at is not None  # `refresh_mistake` refuses a token without it.

    def second_mistake(facts: Facts) -> str | None:
        if facts.user_id != first.user_id:
            return "This token belongs to a different user. Use the same user."
        if facts.issued_at is None or facts.issued_at <= refreshed_at:
            return "This token is not newer than the second. Sign in again, then copy the new one."
        if (facts.session_id, facts.password_at) == (first.session_id, signed_in_at):
            return "This token is from the first session. Copy the one from the private window."
        return None

    second = ask("3 of 3, after signing in again", second_mistake)
    report(
        "Signing in again gives a new session",
        second.session_id is not None and second.session_id != first.session_id,
    )
    report("Signing in again gives a new password time", _is_new_sign_in(second))
    return _verdict(all(passed), out)


def _is_new_sign_in(facts: Facts) -> bool:
    """Whether the token was issued at the moment its password entry says."""
    return (
        facts.password_at is not None
        and facts.issued_at is not None
        and abs(facts.issued_at - facts.password_at) <= SAME_MOMENT_SECONDS
    )


def _verdict(supported: bool, out: Callable[[str], Any]) -> int:
    if supported:
        out("SUPPORTED: this project's tokens can prove a recent password sign-in.")
        return SUPPORTED
    out("NOT SUPPORTED: the proposed check would not be safe. Do not build it as designed.")
    return NOT_SUPPORTED


def main() -> int:
    return run(get_settings())


if __name__ == "__main__":
    sys.exit(main())
