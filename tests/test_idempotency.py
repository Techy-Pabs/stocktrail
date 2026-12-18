"""Idempotency keys on POST /api/v1/sales and POST /api/v1/sales/{sale_id}/returns:
a retry with the same key replays the first response instead of selling or
refunding twice."""

import json
import uuid

import pytest
from sqlalchemy import Text, cast, func, select, text

from app.db.session import SessionLocal
from app.main import app
from app.models import IdempotencyKey, Product, Role, Sale, SaleReturn
from tests.helpers import assert_error, assert_unauthorized, headers_for, run_together

REUSED_MESSAGE = (
    "This Idempotency-Key was already used for a different request. Send a new key with each new request; "
    "reuse a key only to retry exactly the same request."
)


@pytest.fixture
def pharmacy(make_pharmacy):
    return make_pharmacy("Ada Pharmacy")


@pytest.fixture
def owner(pharmacy, make_user):
    return make_user(pharmacy, role=Role.OWNER)


@pytest.fixture
def staff(pharmacy, make_user):
    return make_user(pharmacy, role=Role.STAFF)


@pytest.fixture
def other_staff(pharmacy, make_user):
    return make_user(pharmacy, role=Role.STAFF)


@pytest.fixture
def paracetamol(pharmacy, owner, make_product, make_receipt):
    product = make_product(pharmacy, "Paracetamol 500 mg Tablets")
    make_receipt(owner, [{"product": product, "quantity": 10}])
    return product


def sale_body(product, quantity=2, payment_method="cash"):
    return {"payment_method": payment_method, "lines": [{"product_id": str(product.id), "quantity": quantity}]}


def sell(client, user, key, body):
    headers = headers_for(user) if key is None else headers_for(user) | {"Idempotency-Key": key}
    return client.post("/api/v1/sales", json=body, headers=headers)


def give_back(client, user, key, sale, quantity=1, reason="Unopened"):
    body = {"reason": reason, "lines": [{"sale_line_id": sale["lines"][0]["id"], "quantity": quantity}]}
    headers = headers_for(user) if key is None else headers_for(user) | {"Idempotency-Key": key}
    return client.post(f"/api/v1/sales/{sale['id']}/returns", json=body, headers=headers)


def count(db, model):
    db.expire_all()
    return db.scalar(select(func.count()).select_from(model))


def on_hand(client, user, product):
    return client.get(f"/api/v1/products/{product.id}", headers=headers_for(user)).json()["quantity_on_hand"]


# --- Retries --------------------------------------------------------------------------------------


def test_a_retry_replays_the_first_sale(client, db, staff, paracetamol):
    first = sell(client, staff, "key-1", sale_body(paracetamol))
    assert first.status_code == 201
    assert "Idempotent-Replayed" not in first.headers

    retry = sell(client, staff, "key-1", sale_body(paracetamol))

    assert retry.status_code == 201
    assert retry.headers["Idempotent-Replayed"] == "true"
    # Byte for byte the same response
    assert retry.content == first.content
    assert retry.headers["Content-Type"] == first.headers["Content-Type"] == "application/json"
    # Sold once
    assert count(db, Sale) == 1
    assert on_hand(client, staff, paracetamol) == 8


def test_the_stored_response_is_the_one_sent(client, db, staff, paracetamol):
    response = sell(client, staff, "key-1", sale_body(paracetamol))

    row = db.scalar(select(IdempotencyKey))
    assert (row.user_id, row.pharmacy_id, row.key) == (staff.id, staff.pharmacy_id, "key-1")
    assert row.endpoint == "POST /api/v1/sales"
    assert row.response_status == 201
    # The exact text that was sent, not a re-encoded copy
    stored = db.scalar(select(cast(IdempotencyKey.response_body, Text)))
    assert stored.encode() == response.content


def test_the_same_request_written_differently_is_still_a_retry(client, staff, paracetamol):
    first = sell(client, staff, "key-1", sale_body(paracetamol))
    # The same body, keys in another order and spaced out: the hash is of the checked body
    raw = json.dumps(
        {"lines": [{"quantity": 2, "product_id": str(paracetamol.id)}], "payment_method": "cash"}, indent=4
    )

    retry = client.post(
        "/api/v1/sales",
        content=raw,
        headers=headers_for(staff) | {"Idempotency-Key": "key-1", "Content-Type": "application/json"},
    )

    assert retry.headers["Idempotent-Replayed"] == "true"
    assert retry.content == first.content


@pytest.mark.parametrize(
    "change", [{"quantity": 3}, {"payment_method": "pos"}], ids=["another quantity", "another payment method"]
)
def test_the_same_key_with_a_different_body_is_refused(client, db, staff, paracetamol, change):
    assert sell(client, staff, "key-1", sale_body(paracetamol)).status_code == 201

    response = sell(client, staff, "key-1", sale_body(paracetamol, **change))

    error = assert_error(response, 422, "idempotency_key_reused", REUSED_MESSAGE)
    assert error["details"] == [{"location": "header", "field": "Idempotency-Key", "message": REUSED_MESSAGE}]
    assert count(db, Sale) == 1


def test_the_same_key_on_another_endpoint_or_sale_is_refused(client, db, owner, paracetamol):
    first_sale = sell(client, owner, "sale-1", sale_body(paracetamol)).json()
    second_sale = sell(client, owner, "sale-2", sale_body(paracetamol)).json()

    # A sale's key used again for a return
    assert_error(give_back(client, owner, "sale-1", first_sale), 422, "idempotency_key_reused")
    # A return's key used again for the same body, but on another sale (the path differs)
    assert give_back(client, owner, "return-1", first_sale).status_code == 201
    second_sale["lines"][0]["id"] = first_sale["lines"][0]["id"]
    assert_error(give_back(client, owner, "return-1", second_sale), 422, "idempotency_key_reused")

    assert count(db, SaleReturn) == 1


def test_a_new_key_is_a_new_sale(client, db, staff, paracetamol):
    first = sell(client, staff, "key-1", sale_body(paracetamol)).json()
    second = sell(client, staff, "key-2", sale_body(paracetamol)).json()

    assert first["id"] != second["id"]
    assert count(db, Sale) == 2


def test_a_retried_return_refunds_once(client, db, owner, paracetamol):
    sale = sell(client, owner, "sale-1", sale_body(paracetamol, quantity=5)).json()
    first = give_back(client, owner, "return-1", sale, quantity=2)

    retry = give_back(client, owner, "return-1", sale, quantity=2)

    assert retry.status_code == 201 and retry.headers["Idempotent-Replayed"] == "true"
    assert retry.content == first.content
    assert count(db, SaleReturn) == 1
    line = client.get(f"/api/v1/sales/{sale['id']}", headers=headers_for(owner)).json()["lines"][0]
    assert line["quantity_returned"] == 2
    assert on_hand(client, owner, paracetamol) == 7


# --- Failures are never stored ---------------------------------------------------------------------


def test_a_failed_sale_can_be_retried_with_the_same_key_once_stock_arrives(
    client, db, staff, owner, paracetamol, make_receipt
):
    refused = sell(client, staff, "key-1", sale_body(paracetamol, quantity=15))
    assert_error(refused, 409, "insufficient_stock")
    # The key row was rolled back with everything else
    assert count(db, IdempotencyKey) == 0

    make_receipt(owner, [{"product": paracetamol, "quantity": 10}])
    retry = sell(client, staff, "key-1", sale_body(paracetamol, quantity=15))

    assert retry.status_code == 201
    assert "Idempotent-Replayed" not in retry.headers
    assert on_hand(client, staff, paracetamol) == 5


def test_a_refused_return_can_be_retried_with_the_same_key(client, db, owner, paracetamol):
    sale = sell(client, owner, "sale-1", sale_body(paracetamol, quantity=2)).json()
    assert_error(give_back(client, owner, "return-1", sale, quantity=3), 422, "validation_error")

    assert give_back(client, owner, "return-1", sale, quantity=2).status_code == 201


def test_the_endpoint_is_the_full_route_template(client, db, owner, paracetamol):
    sale = sell(client, owner, "sale-1", sale_body(paracetamol)).json()
    give_back(client, owner, "return-1", sale)

    assert set(db.scalars(select(IdempotencyKey.endpoint))) == {
        "POST /api/v1/sales",
        "POST /api/v1/sales/{sale_id}/returns",
    }


# --- Keys belong to one user -----------------------------------------------------------------------


def test_two_users_can_use_the_same_key(client, db, staff, other_staff, paracetamol):
    mine = sell(client, staff, "same-key", sale_body(paracetamol))
    theirs = sell(client, other_staff, "same-key", sale_body(paracetamol))

    assert (mine.status_code, theirs.status_code) == (201, 201)
    assert "Idempotent-Replayed" not in theirs.headers
    assert mine.json()["id"] != theirs.json()["id"]
    assert count(db, Sale) == 2


# --- The header ------------------------------------------------------------------------------------


MISSING = (
    "The Idempotency-Key header is required. "
    "Send a new UUID with each new request, and the same one only when retrying it."
)
INVALID = "The Idempotency-Key header must be 1 to 100 printable characters, such as a UUID."


def test_a_missing_key_is_400(client, db, staff, owner, paracetamol):
    assert_error(sell(client, staff, None, sale_body(paracetamol)), 400, "bad_request", MISSING)
    sale = sell(client, owner, "sale-1", sale_body(paracetamol)).json()
    assert_error(give_back(client, owner, None, sale), 400, "bad_request", MISSING)
    assert count(db, Sale) == 1


@pytest.mark.parametrize(
    "key",
    ["", "k" * 101, b"caf\xc3\xa9", b"tab\there"],
    ids=["empty", "101 characters", "not ascii", "a control character"],
)
def test_an_invalid_key_is_400(client, staff, paracetamol, key):
    response = client.post(
        "/api/v1/sales", json=sale_body(paracetamol), headers=headers_for(staff) | {"Idempotency-Key": key}
    )
    assert_error(response, 400, "bad_request", INVALID)


@pytest.mark.parametrize(
    "key", ["k" * 100, "a key with spaces", str(uuid.UUID(int=1))], ids=["100 characters", "spaces inside", "a UUID"]
)
def test_valid_keys(client, staff, paracetamol, key):
    assert sell(client, staff, key, sale_body(paracetamol, quantity=1)).status_code == 201


def test_login_and_role_are_checked_before_the_key(client, staff, owner, paracetamol):
    sale = sell(client, owner, "sale-1", sale_body(paracetamol)).json()

    assert_unauthorized(client.post("/api/v1/sales", json=sale_body(paracetamol)))
    # Staff can't make returns at all, key or not
    assert_error(give_back(client, staff, None, sale), 403, "forbidden")


def test_both_routes_document_the_header():
    spec = app.openapi()
    for path in ("/api/v1/sales", "/api/v1/sales/{sale_id}/returns"):
        operation = spec["paths"][path]["post"]
        (header,) = [p for p in operation["parameters"] if p["in"] == "header"]
        assert header["name"] == "Idempotency-Key" and header["required"] is True
        assert "new UUID" in header["description"]
        assert "Idempotent-Replayed" in operation["responses"]["201"]["headers"]
        assert set(operation["responses"]["201"]["content"]["application/json"]["examples"]) == {"first", "replayed"}
        reused = operation["responses"]["422"]["content"]["application/json"]["examples"]["key_reused"]
        assert reused["value"]["error"]["code"] == "idempotency_key_reused"


# --- At the same moment ----------------------------------------------------------------------------


def test_the_same_key_at_the_same_moment_sells_once(client, session_factory, db, staff, paracetamol):
    """Both requests start together. One inserts the key and then waits at
    the product lock the gate holds; the other waits on the key's unique
    index. When the gate opens, the first sells and commits, and the second
    finds its key and replays the first's response."""

    def hold(gate):
        gate.execute(select(Product.id).where(Product.id == paracetamol.id).with_for_update())

    responses = run_together(session_factory, hold, [lambda: sell(client, staff, "key-1", sale_body(paracetamol))] * 2)

    assert [r.status_code for r in responses] == [201, 201]
    assert responses[0].content == responses[1].content
    assert sorted(r.headers.get("Idempotent-Replayed", "") for r in responses) == ["", "true"]
    assert count(db, Sale) == 1
    assert on_hand(client, staff, paracetamol) == 8


# --- Isolation level -------------------------------------------------------------------------------


def test_the_app_uses_read_committed():
    """Selling, returns and idempotency keys depend on it: a statement run
    after waiting for a lock must see what the lock's holder committed. See
    app/services/sales.py. This opens a session exactly as a request does."""
    with SessionLocal() as session:
        assert session.execute(text("SHOW transaction_isolation")).scalar() == "read committed"
