"""Creates and drops the throwaway database of one end-to-end run (issue #17).

Run from `backend/` by the Playwright setup (`frontend/e2e/support/stack.ts`):

    python -m tests.e2e_database create        # prints the URL of the new, empty database
    python -m tests.e2e_database drop NAME     # removes it
    python -m tests.e2e_database list          # names of any left behind by a killed run

`TEST_DATABASE_URL` supplies the server and the role, which needs the CREATEDB privilege. That
database itself is only connected to, never changed. Only names this module generates can be
dropped, so a mistake cannot remove the development or test database.
"""

import re
import secrets
import sys

from sqlalchemy import Engine, text
from sqlalchemy.engine import make_url

from app.core.config import get_settings
from tests.db_support import build_test_engine

NAME_SHAPE = re.compile(r"ra_e2e_[0-9a-f]{12}_test")


def _server() -> tuple[str, Engine]:
    setting = get_settings().test_database_url
    if setting is None:
        raise SystemExit("TEST_DATABASE_URL is not set. See 'Database' in docs/development.md.")
    url = setting.get_secret_value()
    return url, build_test_engine(url).execution_options(isolation_level="AUTOCOMMIT")


def create() -> str:
    """Create an empty database and return its URL, which contains the password."""
    url, engine = _server()
    name = f"ra_e2e_{secrets.token_hex(6)}_test"
    try:
        with engine.connect() as connection:
            connection.execute(text(f"create database {name} template template0 encoding 'UTF8'"))
    finally:
        engine.dispose()
    return make_url(url).set(database=name).render_as_string(hide_password=False)


def drop(name: str) -> None:
    # The name goes into SQL as an identifier, so the exact shape is also what makes this safe.
    if not NAME_SHAPE.fullmatch(name):
        raise SystemExit("Refusing to drop a database that an end-to-end run did not create.")
    _, engine = _server()
    try:
        with engine.connect() as connection:
            connection.execute(text(f"drop database if exists {name} with (force)"))
    finally:
        engine.dispose()


def existing() -> list[str]:
    _, engine = _server()
    try:
        with engine.connect() as connection:
            names = connection.execute(text("select datname from pg_database order by datname"))
            return [name for name in names.scalars() if NAME_SHAPE.fullmatch(name)]
    finally:
        engine.dispose()


if __name__ == "__main__":
    match sys.argv[1:]:
        case ["create"]:
            print(create())
        case ["drop", database_name]:
            drop(database_name)
        case ["list"]:
            print("\n".join(existing()))
        case _:
            raise SystemExit("Usage: python -m tests.e2e_database create | drop NAME | list")
