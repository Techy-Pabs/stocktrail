"""Idempotency keys: the response each successful write request got, so a
retry with the same Idempotency-Key gets it back instead of doing the work
twice. See app/core/idempotency.py for how they are used."""

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    ForeignKeyConstraint,
    Integer,
    String,
    UniqueConstraint,
    Uuid,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSON
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base

MAX_KEY_LENGTH = 100


class IdempotencyKey(Base):
    """One key one user sent, with the response it got. Unlike sales, this
    row is changed once: inserted first, then its response filled in just
    before the request's transaction commits."""

    __tablename__ = "idempotency_keys"
    __table_args__ = (
        CheckConstraint("length(key) >= 1", name="key_not_empty"),
        CheckConstraint("request_hash ~ '^[0-9a-f]{64}$'", name="request_hash_is_sha256"),
        # Filled in together, and only with a success (errors are never stored)
        CheckConstraint("(response_status IS NULL) = (response_body IS NULL)", name="response_complete"),
        CheckConstraint("response_status BETWEEN 200 AND 299", name="response_status_success"),
        # The user is in the row's pharmacy (and so the pharmacy exists)
        ForeignKeyConstraint(["user_id", "pharmacy_id"], ["users.id", "users.pharmacy_id"]),
        # Keys are per user. A second request with a key still in use waits here.
        UniqueConstraint("user_id", "key", name="uq_idempotency_keys_user_id_key"),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        Uuid, primary_key=True, default=uuid.uuid4, server_default=text("gen_random_uuid()")
    )
    pharmacy_id: Mapped[uuid.UUID] = mapped_column(Uuid)
    user_id: Mapped[uuid.UUID] = mapped_column(Uuid)
    key: Mapped[str] = mapped_column(String(MAX_KEY_LENGTH))
    # The method and route template, e.g. "POST /api/v1/sales"
    endpoint: Mapped[str] = mapped_column(String(200))
    # SHA-256 (hex) of the canonical JSON of the body and path parameters
    request_hash: Mapped[str] = mapped_column(String(64))
    response_status: Mapped[int | None] = mapped_column(Integer)
    # JSON, not JSONB, so the exact text is kept (key order and spacing).
    # app/core/idempotency.py always writes and reads it as text, so a replay
    # sends back exactly the bytes the first response sent.
    response_body: Mapped[Any | None] = mapped_column(JSON)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
