"""Idempotency keys: a retried write request replays the first result
instead of doing the work twice.

The client sends a new key (normally a UUID) with each new sale or return,
and the SAME key when it retries that request because it never got an
answer (a dropped connection, a timeout). If the first attempt succeeded,
the retry gets exactly the stored response back, with the header
Idempotent-Replayed: true, and nothing is sold or refunded again.

How it works, all in the request's ONE transaction (run_once):

1. Insert the key's row first: INSERT ... ON CONFLICT DO NOTHING. If another
   request from the same user with the same key is still running, this waits
   on the unique index until that request commits or rolls back.
2. If the row went in, do the work, render the response, store its exact
   text on the row and commit: the work and its stored response are saved
   together or not at all.
3. If the row was already there (the conflict), roll back and read the stored
   row. Same endpoint and same request: send the stored text back, byte for
   byte the same as the first response. Anything else: 422
   idempotency_key_reused.

Errors are never stored. A request that fails rolls back, its key row with
it, so a retry with the same key runs fresh (e.g. a sale refused for lack of
stock can be retried once stock arrives). This depends on READ COMMITTED
(see app/db/session.py): after waiting, step 1 sees the other request's row.

To use it on a new write endpoint: add a parameter of type IdempotencyKey,
pass openapi_extra=OPENAPI_EXTRA to the route decorator, and return
run_once(...) with the work as a function that doesn't commit.
"""

import hashlib
import json
import re
from collections.abc import Callable
from dataclasses import dataclass
from typing import Annotated, Any

from fastapi import Depends, Request, status
from fastapi.responses import JSONResponse, Response
from pydantic import BaseModel
from sqlalchemy import Text, cast, literal, select, update
from sqlalchemy.dialects.postgresql import JSON, insert
from sqlalchemy.orm import Session

from app.core.errors import ApiError, BadRequest
from app.models import IdempotencyKey as KeyRow
from app.models import User
from app.models.idempotency import MAX_KEY_LENGTH

HEADER = "Idempotency-Key"
REPLAYED_HEADER = "Idempotent-Replayed"

# Printable ASCII, space to tilde. (A server strips spaces from either end of
# a header, so only spaces in the middle can arrive.)
KEY_PATTERN = re.compile(rf"[\x20-\x7e]{{1,{MAX_KEY_LENGTH}}}")

MISSING_MESSAGE = (
    f"The {HEADER} header is required. Send a new UUID with each new request, and the same one only when retrying it."
)
INVALID_MESSAGE = f"The {HEADER} header must be 1 to {MAX_KEY_LENGTH} printable characters, such as a UUID."
REUSED_MESSAGE = (
    f"This {HEADER} was already used for a different request. Send a new key with each new request; "
    "reuse a key only to retry exactly the same request."
)


class IdempotencyKeyReused(ApiError):
    """The key was already used for a different request (another endpoint,
    another body, or another sale in the path)."""

    status_code = status.HTTP_422_UNPROCESSABLE_CONTENT
    code = "idempotency_key_reused"


@dataclass(frozen=True)
class KeyedRequest:
    key: str
    # The method and route template, e.g. "POST /api/v1/sales/{sale_id}/returns"
    endpoint: str


def idempotency_key(request: Request) -> KeyedRequest:
    """Reads and checks the Idempotency-Key header: 400 if missing or invalid.

    Read by hand rather than declared with Header(), whose errors would be a
    422; OPENAPI_EXTRA documents it instead."""
    key = request.headers.get(HEADER)
    if key is None:
        raise BadRequest(MISSING_MESSAGE)
    if not KEY_PATTERN.fullmatch(key):
        raise BadRequest(INVALID_MESSAGE)
    return KeyedRequest(key=key, endpoint=f"{request.method} {route_template(request)}")


def route_template(request: Request) -> str:
    """The full route template, e.g. "/api/v1/sales/{sale_id}/returns".

    FastAPI keeps included routers nested, so the matched route only knows
    its own router's part ("/sales/{sale_id}/returns"). The prefixes it sits
    under are the start of the real path: everything before the route's own
    segments. (Path parameters never contain "/", so the segments line up.)
    """
    template = request.scope["route"].path_format
    segments = request.scope["path"].rstrip("/").split("/")
    return "/".join(segments[: len(segments) - template.count("/")]) + template


IdempotencyKey = Annotated[KeyedRequest, Depends(idempotency_key)]

# Documents the header in Swagger for each route that uses it
OPENAPI_EXTRA = {
    "parameters": [
        {
            "name": HEADER,
            "in": "header",
            "required": True,
            "description": "A new UUID for each new request. Reuse it only to retry that same request "
            "(for example after a timeout or a dropped connection): the retry then gets the first "
            f"response back, with `{REPLAYED_HEADER}: true`, and nothing is done twice. 1 to "
            f"{MAX_KEY_LENGTH} printable characters. Keys are yours alone: another user's keys never clash "
            "with yours.",
            "schema": {"type": "string", "minLength": 1, "maxLength": MAX_KEY_LENGTH},
            "example": "0b6f2c9e-4d1a-4e8b-9f3c-7a5d2e1b8c40",
        }
    ]
}


def request_hash(body: BaseModel, path: dict[str, Any]) -> str:
    """SHA-256 (hex) of the request as canonical JSON: the checked body plus
    the path parameters, keys sorted, no spaces. Two requests that mean the
    same thing hash the same, whatever their spacing or key order."""
    canonical = json.dumps(
        {"body": body.model_dump(mode="json"), "path": {name: str(value) for name, value in path.items()}},
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
    )
    return hashlib.sha256(canonical.encode()).hexdigest()


def run_once(
    db: Session,
    user: User,
    request: KeyedRequest,
    *,
    body: BaseModel,
    work: Callable[[], Any],
    response_model: type[BaseModel],
    path: dict[str, Any] | None = None,
    status_code: int = status.HTTP_201_CREATED,
) -> Response:
    """Run work() at most once per key: see the module docstring.

    work() must not commit: this commits once, after storing the response
    with the key, so the two are saved together. Its result is serialized
    with response_model, exactly as FastAPI would send it.
    """
    fingerprint = request_hash(body, path or {})
    try:
        claimed = db.scalar(
            insert(KeyRow)
            .values(
                pharmacy_id=user.pharmacy_id,
                user_id=user.id,
                key=request.key,
                endpoint=request.endpoint,
                request_hash=fingerprint,
            )
            # Waits here while another request holds the same key
            .on_conflict_do_nothing(constraint="uq_idempotency_keys_user_id_key")
            .returning(KeyRow.id)
        )
        if claimed is None:
            # Already used: nothing has been done in this transaction, so end it
            db.rollback()
            return _replay(db, user, request, fingerprint)

        response = JSONResponse(response_model.model_validate(work()).model_dump(mode="json"), status_code=status_code)
        # The exact text sent, stored as it is: the JSON column keeps it
        # unchanged, where a parsed value would come back re-encoded
        sent = cast(literal(response.body.decode(), Text), JSON)
        db.execute(update(KeyRow).where(KeyRow.id == claimed).values(response_status=status_code, response_body=sent))
        db.commit()
    except Exception:
        # The key row goes too, so a retry runs fresh
        db.rollback()
        raise
    return response


def _replay(db: Session, user: User, request: KeyedRequest, fingerprint: str) -> Response:
    # The body read back as text: json::text is exactly the text stored
    endpoint, request_hash, status_code, body = db.execute(
        select(KeyRow.endpoint, KeyRow.request_hash, KeyRow.response_status, cast(KeyRow.response_body, Text)).where(
            KeyRow.user_id == user.id, KeyRow.key == request.key
        )
    ).one()
    if endpoint != request.endpoint or request_hash != fingerprint:
        raise IdempotencyKeyReused(
            REUSED_MESSAGE, details=[{"location": "header", "field": HEADER, "message": REUSED_MESSAGE}]
        )
    return Response(
        body.encode(), status_code=status_code, media_type="application/json", headers={REPLAYED_HEADER: "true"}
    )
