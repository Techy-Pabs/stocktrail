"""Logs: JSON lines in production, one line per request, and never a
password, token or Idempotency-Key value."""

import io
import json
import logging
import sys

import pytest

from app.core.logging import JsonFormatter, configure_logging, redact
from app.db.session import ENGINE_OPTIONS
from app.services import sales as sales_service

PASSWORD = "Pa55word-only-in-this-test"
KEY = "idem-key-only-in-this-test-7f3a"


@pytest.fixture
def production_logs():
    """Turn on production logging for one test, writing into a buffer, then
    put back whatever was there before (pytest's own handlers included)."""
    root = logging.getLogger()
    saved_handlers, saved_level = root.handlers[:], root.level
    uvicorn = {name: (logging.getLogger(name).handlers[:], logging.getLogger(name).propagate) for name in
               ("uvicorn", "uvicorn.error", "uvicorn.access")}  # fmt: skip
    buffer = io.StringIO()
    configure_logging(production=True, stream=buffer)
    yield buffer
    root.handlers[:], root.level = saved_handlers, saved_level
    for name, (handlers, propagate) in uvicorn.items():
        logging.getLogger(name).handlers[:] = handlers
        logging.getLogger(name).propagate = propagate


def lines(buffer: io.StringIO) -> list[dict]:
    return [json.loads(line) for line in buffer.getvalue().splitlines()]


def test_production_logs_are_one_json_object_per_line(production_logs):
    logging.getLogger("app.test").info("hello %s", "world", extra={"answer": 42})

    [entry] = lines(production_logs)
    assert entry["level"] == "INFO"
    assert entry["logger"] == "app.test"
    assert entry["message"] == "hello world"
    assert entry["answer"] == 42
    assert entry["time"].endswith("+00:00")


def test_info_is_logged_and_debug_is_not(production_logs):
    logging.getLogger("app.test").debug("not shown")
    logging.getLogger("app.test").info("shown")

    assert [entry["message"] for entry in lines(production_logs)] == ["shown"]


def test_every_request_is_logged_without_its_query_string(client, production_logs):
    client.get("/api/v1/health?token=abc123")

    [entry] = [entry for entry in lines(production_logs) if entry["logger"] == "app.requests"]
    assert entry["method"] == "GET"
    assert entry["path"] == "/api/v1/health"
    assert entry["status"] == 200
    assert isinstance(entry["duration_ms"], float)
    assert "abc123" not in production_logs.getvalue()


def test_secrets_sent_to_the_api_never_reach_the_logs(quiet_client, register, login, monkeypatch, production_logs):
    """A password (register, login, a wrong current password), a token, an
    Idempotency-Key and an unexpected crash whose message contains all
    three: none of them may appear in what was logged."""
    assert register(email="ada@example.com", password=PASSWORD).status_code == 201
    token = login("ada@example.com", PASSWORD).json()["access_token"]
    headers = {"Authorization": f"Bearer {token}", "Idempotency-Key": KEY}
    quiet_client.patch(
        "/api/v1/me/password",
        json={"current_password": "wrong-" + PASSWORD, "new_password": "x" + PASSWORD},
        headers=headers,
    )

    def crash(*args, **kwargs):
        raise RuntimeError(f"boom: password={PASSWORD} token={token} Idempotency-Key: {KEY}")

    monkeypatch.setattr(sales_service, "create_sale", crash)
    response = quiet_client.post(
        "/api/v1/sales",
        json={
            "payment_method": "cash",
            "lines": [{"product_id": "00000000-0000-0000-0000-000000000001", "quantity": 1}],
        },
        headers=headers,
    )
    assert response.status_code == 500

    logged = production_logs.getvalue()
    assert "Unhandled error on POST /api/v1/sales" in logged  # the crash was logged...
    assert "RuntimeError" in logged
    for secret in (PASSWORD, token, KEY, token.split(".")[1]):
        assert secret not in logged  # ...without what it contained


@pytest.mark.parametrize(
    "text",
    [
        f"password={PASSWORD}",
        f'{{"password": "{PASSWORD}"}}',
        f"new_password: '{PASSWORD}'",
        f"Authorization: Bearer {PASSWORD}",
        f"Idempotency-Key: {KEY}",
        f"idempotency_key={KEY}",
        f"JWT_SECRET_KEY={PASSWORD}",
        f"access_token={PASSWORD}",
        f"eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxIn0.{PASSWORD}",
        f"$argon2id$v=19$m=65536,t=3,p=4${PASSWORD}",
    ],
)
def test_redact_masks_anything_shaped_like_a_secret(text):
    assert PASSWORD not in redact(text) and KEY not in redact(text)


def test_redact_leaves_ordinary_text_alone():
    text = "POST /api/v1/sales 201 in 12.5 ms for pharmacy 4f0c"
    assert redact(text) == text


def test_json_logs_redact_inside_extra_fields_and_tracebacks():
    record = logging.LogRecord("app", logging.ERROR, __file__, 1, "failed", None, None)
    record.detail = {"password": PASSWORD}
    try:
        raise ValueError(f"token={PASSWORD}")
    except ValueError:
        record.exc_info = sys.exc_info()

    assert PASSWORD not in JsonFormatter().format(record)


def test_database_errors_never_include_the_values_being_saved():
    # A failed INSERT would otherwise print its parameters: a password hash,
    # an Idempotency-Key
    assert ENGINE_OPTIONS["hide_parameters"] is True


def test_uvicorns_access_log_is_off_and_its_other_logs_come_through(production_logs):
    logging.getLogger("uvicorn.access").info('1.2.3.4:5 - "GET /api/v1/health?token=abc HTTP/1.1" 200')
    logging.getLogger("uvicorn.error").info("Uvicorn running", extra={"color_message": "\x1b[1mUvicorn\x1b[0m"})

    [entry] = lines(production_logs)
    assert entry == {"time": entry["time"], "level": "INFO", "logger": "uvicorn.error", "message": "Uvicorn running"}
