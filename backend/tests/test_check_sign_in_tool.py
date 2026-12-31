"""The sign-in check: its verdicts, its help with mistakes, and that it prints no claim."""

import re
import time
from typing import Any

import pytest

from app.tools import check_sign_in as tool
from tests import auth_support as a

# The sign-in was two minutes ago, so that every token is still valid and none is in the future.
SIGNED_IN = int(time.time()) - 120
SESSION = "aaaaaaaa-1111-4111-8111-aaaaaaaaaaaa"
NEW_SESSION = "bbbbbbbb-2222-4222-8222-bbbbbbbbbbbb"
OTHER_USER = "99999999-2222-4333-8444-555555555555"


def token(issued: int, session: Any, password: Any, **claims: Any) -> str:
    """A token issued `issued` seconds after the sign-in; `password` is likewise relative."""
    amr = [{"method": "password", "timestamp": SIGNED_IN + password}]
    values = {
        "iat": SIGNED_IN + issued,
        "exp": SIGNED_IN + issued + 3600,
        "session_id": session,
        "amr": amr,
        **claims,
    }
    return a.make_token(a.valid_claims(**values))


FIRST = token(0, SESSION, 0)
REFRESHED = token(70, SESSION, 0)
SECOND = token(100, NEW_SESSION, 100)


def run(*tokens: str, keys: a.FakeKeys | None = None) -> tuple[int, str]:
    lines: list[str] = []
    remaining = iter(tokens)
    code = tool.run(
        a.auth_settings(),
        read_token=lambda prompt: next(remaining),
        keys=keys or a.FakeKeys({a.KID: a.EC_KEY.public_key()}),
        out=lines.append,
    )
    assert next(remaining, None) is None, "the tool did not ask for every token"
    output = "\n".join(lines)
    assert_nothing_private(output, *tokens)
    return code, output


def assert_nothing_private(output: str, *tokens: str) -> None:
    values = [a.USER_ID, OTHER_USER, SESSION, NEW_SESSION, a.SECRET_EMAIL, a.SECRET_NAME]
    for value in (*values, *tokens, *(part for t in tokens for part in t.split(".") if part)):
        assert value not in output
    # Nor a time that would say when the user signed in.
    assert not re.search(r"\d{9,}", output)


def failed(output: str) -> list[str]:
    return re.findall(r"^  NO   (.*)$", output, re.MULTILINE)


def test_the_expected_behaviour_is_supported() -> None:
    code, output = run(FIRST, REFRESHED, SECOND)

    assert code == 0
    assert output.endswith("SUPPORTED: this project's tokens can prove a recent password sign-in.")
    assert "NOT SUPPORTED" not in output
    assert "Token lifetime: 3600 seconds" in output
    assert output.count("  yes  ") == 7
    assert failed(output) == []


def test_other_sign_in_methods_beside_the_password_are_ignored() -> None:
    amr = [
        {"method": "token_refresh", "timestamp": SIGNED_IN + 70},
        {"method": "password", "timestamp": SIGNED_IN},
    ]

    assert run(FIRST, token(70, SESSION, 0, amr=amr), SECOND)[0] == 0


@pytest.mark.parametrize(
    ("tokens", "expected"),
    [
        # The dangerous one: a refresh that looks like a new password sign-in.
        ((FIRST, token(70, SESSION, 70), SECOND), ["A refresh keeps the password time"]),
        (
            (FIRST, token(70, SESSION, 0, amr=a.MISSING), SECOND),
            ["A refresh keeps the password time"],
        ),
        ((FIRST, token(70, NEW_SESSION, 0), SECOND), ["A refresh keeps the same session"]),
        (
            (FIRST, REFRESHED, token(100, SESSION, 100)),
            ["Signing in again gives a new session"],
        ),
        (
            (FIRST, REFRESHED, token(100, a.MISSING, 100)),
            ["Signing in again gives a new session"],
        ),
        (
            (FIRST, REFRESHED, token(100, NEW_SESSION, 0)),
            ["Signing in again gives a new password time"],
        ),
        (
            (token(0, SESSION, 30), token(70, SESSION, 30), SECOND),
            ["The password time is the time of the sign-in"],
        ),
    ],
)
def test_each_unsafe_behaviour_is_not_supported(
    tokens: tuple[str, ...], expected: list[str]
) -> None:
    code, output = run(*tokens)

    assert code == 1
    assert "NOT SUPPORTED" in output.splitlines()[-1]
    assert failed(output) == expected


PASSWORD = {"method": "password", "timestamp": SIGNED_IN}


@pytest.mark.parametrize(
    "amr",
    [
        a.MISSING,
        None,
        [],
        "password",
        ["password"],  # The text form has no time.
        [{"method": "password"}],
        [{"method": "password", "timestamp": str(SIGNED_IN)}],
        [{"method": "password", "timestamp": True}],
        [{"method": "otp", "timestamp": SIGNED_IN}],
        [PASSWORD, PASSWORD],
    ],
)
def test_an_unusable_password_entry_ends_the_check(amr: Any) -> None:
    code, output = run(token(0, SESSION, 0, amr=amr))

    assert code == 1
    assert failed(output) == ["The token has exactly one password entry, with a time"]


@pytest.mark.parametrize("session", [a.MISSING, "", 5])
def test_a_missing_session_identifier_ends_the_check(session: Any) -> None:
    code, output = run(token(0, session, 0))

    assert code == 1
    assert failed(output) == ["The token has a session identifier"]


@pytest.mark.parametrize(
    ("tokens", "hint"),
    [
        ((REFRESHED, FIRST, REFRESHED, SECOND), "This token is from a refresh."),
        ((FIRST, FIRST, REFRESHED, SECOND), "not newer than the first"),
        ((FIRST, token(30, SESSION, 0), REFRESHED, SECOND), "came too soon"),
        ((FIRST, SECOND, REFRESHED, SECOND), "looks like a new sign-in"),
        ((FIRST, token(70, SESSION, 0, sub=OTHER_USER), REFRESHED, SECOND), "a different user"),
        ((FIRST, REFRESHED, REFRESHED, SECOND), "not newer than the second"),
        ((FIRST, REFRESHED, token(90, SESSION, 0), SECOND), "from the first session"),
        (
            (FIRST, REFRESHED, token(100, NEW_SESSION, 100, sub=OTHER_USER), SECOND),
            "a different user",
        ),
        (("SYNTHETIC-NOT-A-TOKEN", FIRST, REFRESHED, SECOND), "would reject this token"),
        ((a.make_token(key=a.OTHER_EC_KEY), FIRST, REFRESHED, SECOND), "would reject this token"),
    ],
)
def test_a_mistake_is_explained_and_can_be_corrected(tokens: tuple[str, ...], hint: str) -> None:
    code, output = run(*tokens)

    assert code == 0
    assert output.count(hint) == 1


def test_too_many_mistakes_conclude_nothing() -> None:
    code, output = run(FIRST, FIRST, FIRST, FIRST)

    assert code == 2
    assert "NOT FINISHED" in output.splitlines()[-1]
    assert "SUPPORTED" not in output


def test_unavailable_signing_keys_conclude_nothing() -> None:
    code, output = run(FIRST, keys=a.FakeKeys(unavailable=True))

    assert code == 2
    assert "Could not fetch the signing keys" in output


def test_a_missing_project_url_is_explained_before_asking_for_a_token() -> None:
    lines: list[str] = []

    def never(prompt: str) -> str:
        raise AssertionError("asked for a token")

    code = tool.run(a.auth_settings(supabase_url=None), read_token=never, out=lines.append)

    assert code == 2
    assert "SUPABASE_URL is not set" in lines[0]


def test_the_prompts_hide_the_input_and_say_which_token_is_wanted() -> None:
    assert tool.run.__defaults__ is not None
    assert tool.run.__defaults__[0] is tool.getpass.getpass
    prompts: list[str] = []
    remaining = iter((FIRST, REFRESHED, SECOND))

    def read(prompt: str) -> str:
        prompts.append(prompt)
        return next(remaining)

    keys = a.FakeKeys({a.KID: a.EC_KEY.public_key()})
    tool.run(a.auth_settings(), read_token=read, keys=keys, out=lambda _: None)

    assert [prompt.split(":")[0] for prompt in prompts] == [
        "1 of 3, after signing in",
        "2 of 3, after a refresh",
        "3 of 3, after signing in again",
    ]
