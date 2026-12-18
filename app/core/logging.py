"""Logging: JSON lines in production, readable lines in development, INFO in
both, and nothing secret in either.

What keeps secrets out of the logs, from the most important down:

1. Nothing logs them. Requests are logged as method, path, status and time
   only: never headers (Authorization, Idempotency-Key), query strings or
   bodies (passwords).
2. Database errors leave out their parameters (hide_parameters in
   app/db/session.py), so a failed INSERT can't log a password hash or an
   Idempotency-Key it was saving.
3. As a last net, every finished log line, tracebacks included, is passed
   through redact(), which masks anything shaped like a token, a password
   hash, or a password, token, secret or Idempotency-Key value.
"""

import json
import logging
import re
import sys
from datetime import UTC, datetime
from typing import TextIO

# Each pattern, and what replaces it. Keys are matched in any case, with any
# of the separators a log line might use (key=value, "key": "value", Key: value).
_VALUE = r"""(?:"[^"]*"|'[^']*'|[^\s,;}&]+)"""
REDACTIONS = [
    # A JWT: three base64 parts, the first always starting eyJ ('{"')
    (re.compile(r"eyJ[\w-]+\.[\w-]+\.[\w-]+"), "[redacted token]"),
    (re.compile(r"(?i)\bbearer\s+[\w.~+/=-]+"), "Bearer [redacted]"),
    (re.compile(r"\$argon2[\w$=,+/.-]+"), "[redacted hash]"),
    (
        re.compile(
            r"(?i)((?:idempotency[-_ ]?key|password\w*|passwd|secret\w*|token\w*|authorization)"
            r"""["']?\s*[:=]\s*)""" + _VALUE
        ),
        r"\1[redacted]",
    ),
]


def redact(text: str) -> str:
    for pattern, replacement in REDACTIONS:
        text = pattern.sub(replacement, text)
    return text


# Attributes every LogRecord has; anything else was passed with extra={...}
# (color_message is uvicorn's copy of the message with terminal colours.)
_STANDARD = set(vars(logging.LogRecord("", 0, "", 0, "", None, None))) | {
    "message",
    "asctime",
    "taskName",
    "color_message",
}


class JsonFormatter(logging.Formatter):
    """One JSON object per line: time, level, logger, message, any extra
    fields (such as a request's method, path, status and duration), and the
    traceback if there is one."""

    def format(self, record: logging.LogRecord) -> str:
        entry = {
            "time": datetime.fromtimestamp(record.created, UTC).isoformat(timespec="milliseconds"),
            "level": record.levelname,
            "logger": record.name,
            "message": record.getMessage(),
        }
        entry |= {key: value for key, value in vars(record).items() if key not in _STANDARD}
        if record.exc_info:
            entry["exception"] = self.formatException(record.exc_info)
        # Each text redacted before encoding (inside a JSON string, quotes are
        # escaped and the patterns wouldn't see "password": "..." as written),
        # then the whole line, for secrets in nested extra fields
        entry = {key: redact(value) if isinstance(value, str) else value for key, value in entry.items()}
        return redact(json.dumps(entry, default=str, ensure_ascii=False))


class ReadableFormatter(logging.Formatter):
    """The development format, redacted the same way."""

    def __init__(self):
        super().__init__("%(levelname)s:     %(name)s: %(message)s")

    def format(self, record: logging.LogRecord) -> str:
        return redact(super().format(record))


def configure_logging(production: bool, stream: TextIO | None = None) -> logging.Handler:
    """Send every log, the app's and uvicorn's, through one handler at INFO.
    Returns the handler (the tests read from it)."""
    handler = logging.StreamHandler(stream or sys.stdout)
    handler.setFormatter(JsonFormatter() if production else ReadableFormatter())
    root = logging.getLogger()
    root.handlers[:] = [handler]
    root.setLevel(logging.INFO)
    # uvicorn sets up its own handlers before importing the app; route its
    # messages through ours instead, so they are formatted and redacted too.
    for name in ("uvicorn", "uvicorn.error"):
        uvicorn_logger = logging.getLogger(name)
        uvicorn_logger.handlers.clear()
        uvicorn_logger.propagate = True
    # uvicorn's access log is off: its lines include the query string and
    # the client's address. The app logs every request itself (app/main.py).
    # (scripts/start.sh also passes --no-access-log.)
    access = logging.getLogger("uvicorn.access")
    access.handlers.clear()
    access.propagate = False
    return handler
