"""Small helpers shared by the tests."""

import threading
import uuid
from contextlib import contextmanager

from sqlalchemy import event

from app.core.security import create_access_token

UNAUTHORIZED_MESSAGE = "Could not validate credentials"


def assert_error(response, status_code: int, code: str, message: str | None = None) -> dict:
    """Check a response is an error in the shared format; returns the "error" part."""
    assert response.status_code == status_code, response.text
    body = response.json()
    assert set(body) == {"error"}
    error = body["error"]
    assert set(error) == {"code", "message", "details"}
    assert error["code"] == code
    assert isinstance(error["message"], str) and error["message"]
    assert isinstance(error["details"], list)
    if message is not None:
        assert error["message"] == message
    return error


def assert_unauthorized(response) -> None:
    """The one 401 sent for every token failure."""
    assert_error(response, 401, "not_authenticated", UNAUTHORIZED_MESSAGE)
    assert response.headers["WWW-Authenticate"] == "Bearer"


def bearer(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def headers_for(user) -> dict[str, str]:
    """A valid Bearer header for this user, as if they had just logged in."""
    return bearer(create_access_token(user.id, user.token_version))


def new_key() -> dict[str, str]:
    """An Idempotency-Key header with a new key, as a client sends with each new sale or return."""
    return {"Idempotency-Key": str(uuid.uuid4())}


@contextmanager
def statements_about(engine, table: str = ""):
    """Collects the SQL statements that run inside the with block: all of them,
    or only those that mention a table."""
    seen: list[str] = []

    def record(conn, cursor, statement, parameters, context, executemany):
        if f" {table}" in statement:
            seen.append(statement)

    event.listen(engine, "before_cursor_execute", record)
    try:
        yield seen
    finally:
        event.remove(engine, "before_cursor_execute", record)


def run_together(session_factory, hold, calls, wait=1.0):
    """Line calls up behind a lock, then let them all go at the same moment.

    hold(gate) takes a lock in a separate session (the gate). Each call runs
    in its own thread and must end up waiting, on that lock or on another
    call. Checks they all are, releases the gate, waits for them, and returns
    each call's result, or the exception it raised.
    """
    gate = session_factory()
    results = [None] * len(calls)

    def run(index, call):
        try:
            results[index] = call()
        except Exception as error:  # a deadlock would land here
            results[index] = error

    try:
        hold(gate)
        threads = [threading.Thread(target=run, args=(index, call)) for index, call in enumerate(calls)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=wait)
            assert thread.is_alive(), "every call should be waiting at the gate"
        gate.rollback()
        for thread in threads:
            thread.join(timeout=30)
            assert not thread.is_alive()
    finally:
        gate.close()
    return results
