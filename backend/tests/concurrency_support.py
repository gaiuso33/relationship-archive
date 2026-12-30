"""Helpers for tests of requests that run at the same moment."""

import threading
import time
from collections.abc import Callable
from typing import Any

from sqlalchemy import Engine, text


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
