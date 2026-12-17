"""Receiving stock: /api/v1/stock/receipts."""

from datetime import UTC, date, datetime, timedelta

import pytest
from sqlalchemy import func, select

from app.models import Batch, MovementType, Role, StockMovement, StockReceipt
from app.services import stock as service
from app.services.stock import pharmacy_today, quantities_on_hand, quantity_on_hand
from tests.helpers import assert_error, headers_for, statements_about

TODAY = pharmacy_today()
NEXT_YEAR = TODAY + timedelta(days=365)
MISSING_ID = "00000000-0000-0000-0000-000000000000"


@pytest.fixture
def pharmacy(make_pharmacy):
    return make_pharmacy("Ada Pharmacy")


@pytest.fixture
def other_pharmacy(make_pharmacy):
    return make_pharmacy("Other Pharmacy")


@pytest.fixture
def owner(pharmacy, make_user):
    return make_user(pharmacy, role=Role.OWNER, full_name="Ada Owner")


@pytest.fixture
def manager(pharmacy, make_user):
    return make_user(pharmacy, role=Role.MANAGER, full_name="Musa Manager")


@pytest.fixture
def staff(pharmacy, make_user):
    return make_user(pharmacy, role=Role.STAFF)


@pytest.fixture
def paracetamol(pharmacy, make_product):
    return make_product(pharmacy, "Paracetamol 500 mg Tablets", unit="pack", barcode="2012345678903")


@pytest.fixture
def amoxicillin(pharmacy, make_product):
    return make_product(pharmacy, "Amoxicillin Suspension", form="suspension", unit="bottle", selling_price_kobo=185000)


@pytest.fixture
def supplier(pharmacy, make_supplier):
    return make_supplier(pharmacy, "Mainland Pharma Distributors Ltd")


def line(product, **fields):
    return {
        "product_id": str(product.id),
        "batch_number": "PA2611",
        "expiry_date": NEXT_YEAR.isoformat(),
        "quantity": 50,
        "unit_cost_kobo": 35000,
    } | fields


def receive(client, user, lines, **fields):
    return client.post("/api/v1/stock/receipts", json={"lines": lines} | fields, headers=headers_for(user))


def counts(db) -> tuple[int, int, int]:
    """(receipts, batches, movements) saved."""
    return tuple(db.scalar(select(func.count()).select_from(model)) for model in (StockReceipt, Batch, StockMovement))


# --- A full receipt --------------------------------------------------------------


def test_full_receipt_creates_batches_movements_and_totals(client, db, owner, supplier, paracetamol, amoxicillin):
    lines = [
        line(paracetamol, batch_number="PA2611", quantity=50, unit_cost_kobo=35000),
        line(amoxicillin, batch_number="AM2609", expiry_date=None, quantity=24, unit_cost_kobo=120000),
    ]

    response = receive(client, owner, lines, supplier_id=str(supplier.id), reference="INV-0418", notes="Seals intact")

    assert response.status_code == 201, response.text
    body = response.json()
    assert body["supplier"] == {"id": str(supplier.id), "name": "Mainland Pharma Distributors Ltd"}
    assert body["received_by"] == {"id": str(owner.id), "full_name": "Ada Owner"}
    assert (body["reference"], body["notes"]) == ("INV-0418", "Seals intact")
    assert [(item["product_name"], item["unit"], item["batch_number"], item["quantity"]) for item in body["lines"]] == [
        ("Paracetamol 500 mg Tablets", "pack", "PA2611", 50),
        ("Amoxicillin Suspension", "bottle", "AM2609", 24),
    ]
    first, second = body["lines"]
    assert (first["barcode"], first["expiry_date"], first["unit_cost_kobo"]) == (
        "2012345678903",
        NEXT_YEAR.isoformat(),
        35000,
    )
    assert second["expiry_date"] is None
    assert [item["line_total_kobo"] for item in body["lines"]] == [1_750_000, 2_880_000]
    assert body["total_cost_kobo"] == 4_630_000

    # In the database: one receipt, one batch per line, one received movement per batch
    assert counts(db) == (1, 2, 2)
    receipt = db.get(StockReceipt, body["id"])
    assert (receipt.pharmacy_id, receipt.received_by, receipt.supplier_id) == (owner.pharmacy_id, owner.id, supplier.id)
    batches = db.scalars(select(Batch).order_by(Batch.line_number)).all()
    assert [str(b.id) for b in batches] == [item["batch_id"] for item in body["lines"]]
    assert [(b.line_number, b.product_id, b.receipt_id) for b in batches] == [
        (1, paracetamol.id, receipt.id),
        (2, amoxicillin.id, receipt.id),
    ]
    movements = db.scalars(select(StockMovement)).all()
    assert {(m.batch_id, m.movement_type, m.quantity, m.receipt_id, m.created_by) for m in movements} == {
        (batches[0].id, MovementType.RECEIVED, 50, receipt.id, owner.id),
        (batches[1].id, MovementType.RECEIVED, 24, receipt.id, owner.id),
    }


def test_quantities_on_hand_after_two_receipts(client, db, owner, paracetamol, amoxicillin):
    receive(client, owner, [line(paracetamol, quantity=50), line(amoxicillin, quantity=24)])
    receive(client, owner, [line(paracetamol, batch_number="PA2702", quantity=30)])

    assert quantity_on_hand(db, owner.pharmacy_id, paracetamol.id) == 80
    assert quantity_on_hand(db, owner.pharmacy_id, amoxicillin.id) == 24
    assert quantities_on_hand(db, owner.pharmacy_id, [paracetamol.id, amoxicillin.id]) == {
        paracetamol.id: 80,
        amoxicillin.id: 24,
    }
    assert counts(db) == (2, 3, 3)


def test_supplier_reference_and_notes_are_optional(client, owner, paracetamol):
    body = receive(client, owner, [line(paracetamol)]).json()

    assert (body["supplier"], body["reference"], body["notes"]) == (None, None, None)


def test_received_at_defaults_to_now(client, owner, paracetamol):
    before = datetime.now(UTC)
    body = receive(client, owner, [line(paracetamol)]).json()

    received = datetime.fromisoformat(body["received_at"])
    assert before - timedelta(seconds=5) <= received <= datetime.now(UTC)


def test_received_at_in_the_past_is_kept(client, owner, paracetamol):
    two_days_ago = (datetime.now(UTC) - timedelta(days=2)).replace(microsecond=0)

    body = receive(client, owner, [line(paracetamol)], received_at=two_days_ago.isoformat()).json()

    assert datetime.fromisoformat(body["received_at"]) == two_days_ago


def test_same_product_in_two_batches_is_fine(client, db, owner, paracetamol):
    lines = [line(paracetamol, batch_number="PA2611"), line(paracetamol, batch_number="PA2612")]

    assert receive(client, owner, lines).status_code == 201
    assert counts(db) == (1, 2, 2)


def test_batch_number_and_text_fields_are_trimmed(client, owner, paracetamol):
    body = receive(client, owner, [line(paracetamol, batch_number="  PA2611 ")], reference=" INV-1 ").json()

    assert (body["lines"][0]["batch_number"], body["reference"]) == ("PA2611", "INV-1")


def test_big_line_totals_dont_overflow(client, owner, paracetamol):
    # 1,000,000 units at 2,000,000,000 kobo: far beyond a 32-bit integer
    body = receive(client, owner, [line(paracetamol, quantity=1_000_000, unit_cost_kobo=2_000_000_000)]).json()

    assert body["total_cost_kobo"] == 2_000_000_000_000_000


# --- All or nothing --------------------------------------------------------------


def test_one_bad_line_saves_nothing(client, db, owner, paracetamol, amoxicillin):
    lines = [line(paracetamol), line(amoxicillin), line(paracetamol, product_id=MISSING_ID, batch_number="X1")]

    error = assert_error(receive(client, owner, lines), 422, "validation_error")

    assert [d["field"] for d in error["details"]] == ["lines[2].product_id"]
    assert counts(db) == (0, 0, 0)


def test_a_database_failure_part_way_saves_nothing(quiet_client, db, owner, paracetamol, amoxicillin, monkeypatch):
    # The LAST movement is made invalid (quantity 0, refused by a CHECK), after
    # the receipt, both batches and the first movement were already added
    real_movement = service.StockMovement
    made = []

    def movement_that_fails_on_the_last_line(**fields):
        made.append(fields)
        if len(made) == 2:
            fields["quantity"] = 0
        return real_movement(**fields)

    monkeypatch.setattr(service, "StockMovement", movement_that_fails_on_the_last_line)

    response = receive(quiet_client, owner, [line(paracetamol), line(amoxicillin)])

    assert_error(response, 500, "internal_error")
    assert counts(db) == (0, 0, 0)


# --- Every problem reported, by line ------------------------------------------------


def test_all_problems_are_reported_together_by_position(client, db, owner, paracetamol, amoxicillin):
    lines = [
        line(paracetamol),
        line(amoxicillin, expiry_date=TODAY.isoformat()),
        line(paracetamol, product_id=MISSING_ID),
        line(amoxicillin, quantity=0),
    ]

    error = assert_error(receive(client, owner, lines), 422, "validation_error")

    # The quantity is checked first (when the body is read), so it's the only one
    # reported; fix it, and the rest come back together
    assert [d["field"] for d in error["details"]] == ["lines[3].quantity"]
    lines[3]["quantity"] = 5
    error = assert_error(receive(client, owner, lines), 422, "validation_error")
    assert [d["field"] for d in error["details"]] == ["lines[1].expiry_date", "lines[2].product_id"]
    assert counts(db) == (0, 0, 0)


@pytest.mark.parametrize(
    "expiry, message",
    [
        (TODAY - timedelta(days=30), "already expired or expires today"),
        (TODAY - timedelta(days=1), "already expired or expires today"),
        (TODAY, "already expired or expires today"),
    ],
    ids=["expired-last-month", "expired-yesterday", "expires-today"],
)
def test_expired_or_same_day_stock_is_refused(client, db, owner, paracetamol, expiry, message):
    error = assert_error(
        receive(client, owner, [line(paracetamol, expiry_date=expiry.isoformat())]), 422, "validation_error"
    )

    assert error["details"][0]["field"] == "lines[0].expiry_date"
    assert message in error["details"][0]["message"]
    assert f"must expire after {TODAY}" in error["details"][0]["message"]
    assert counts(db) == (0, 0, 0)


def test_expiry_tomorrow_is_fine(client, owner, paracetamol):
    response = receive(client, owner, [line(paracetamol, expiry_date=(TODAY + timedelta(days=1)).isoformat())])

    assert response.status_code == 201


def test_expiry_before_the_received_date_is_refused(client, db, owner, paracetamol):
    # Received ten days ago, but the batch expired five days ago
    received = datetime.now(UTC) - timedelta(days=10)
    expiry = TODAY - timedelta(days=5)

    response = receive(
        client, owner, [line(paracetamol, expiry_date=expiry.isoformat())], received_at=received.isoformat()
    )

    error = assert_error(response, 422, "validation_error")
    assert error["details"][0]["field"] == "lines[0].expiry_date"
    assert counts(db) == (0, 0, 0)


def test_received_at_in_the_future_is_refused(client, db, owner, paracetamol):
    tomorrow = datetime.now(UTC) + timedelta(days=1)

    error = assert_error(
        receive(client, owner, [line(paracetamol)], received_at=tomorrow.isoformat()), 422, "validation_error"
    )

    assert [(d["field"], d["message"]) for d in error["details"]] == [
        ("received_at", "received_at can't be in the future")
    ]
    assert counts(db) == (0, 0, 0)


def test_received_at_needs_a_time_zone(client, owner, paracetamol):
    error = assert_error(
        receive(client, owner, [line(paracetamol)], received_at="2026-12-01T10:00:00"), 422, "validation_error"
    )

    assert error["details"][0]["field"] == "received_at"


def test_archived_product_is_refused(client, db, owner, pharmacy, make_product):
    archived = make_product(pharmacy, "Old Syrup", form="syrup", is_active=False)

    error = assert_error(receive(client, owner, [line(archived)]), 422, "validation_error")

    assert error["details"][0]["field"] == "lines[0].product_id"
    assert "archived" in error["details"][0]["message"]
    assert counts(db) == (0, 0, 0)


def test_archived_supplier_is_refused(client, db, owner, pharmacy, make_supplier, paracetamol):
    archived = make_supplier(pharmacy, "Closed Wholesaler", is_active=False)

    error = assert_error(
        receive(client, owner, [line(paracetamol)], supplier_id=str(archived.id)), 422, "validation_error"
    )

    assert error["details"][0]["field"] == "supplier_id"
    assert "archived" in error["details"][0]["message"]
    assert counts(db) == (0, 0, 0)


def test_unknown_supplier_is_refused(client, owner, paracetamol):
    error = assert_error(receive(client, owner, [line(paracetamol)], supplier_id=MISSING_ID), 422, "validation_error")

    assert [(d["field"], d["message"]) for d in error["details"]] == [("supplier_id", "Supplier not found")]


@pytest.mark.parametrize("second_batch_number", ["PA2611", "pa2611", " PA2611 "], ids=["same", "lowercase", "spaces"])
def test_duplicate_lines_are_refused(client, db, owner, paracetamol, second_batch_number):
    lines = [line(paracetamol), line(paracetamol, batch_number=second_batch_number)]

    error = assert_error(receive(client, owner, lines), 422, "validation_error")

    assert error["details"] == [
        {
            "location": "body",
            "field": "lines[1].batch_number",
            "message": "Same product, batch number and expiry date as lines[0]: combine them into one line",
        }
    ]
    assert counts(db) == (0, 0, 0)


def test_same_batch_number_with_a_different_expiry_is_two_lines(client, owner, paracetamol):
    lines = [line(paracetamol), line(paracetamol, expiry_date=(NEXT_YEAR + timedelta(days=30)).isoformat())]

    assert receive(client, owner, lines).status_code == 201


@pytest.mark.parametrize(
    "change, field",
    [
        ({"quantity": 0}, "lines[0].quantity"),
        ({"quantity": -5}, "lines[0].quantity"),
        ({"quantity": 1_000_001}, "lines[0].quantity"),
        ({"quantity": 2.5}, "lines[0].quantity"),
        ({"quantity": "50"}, "lines[0].quantity"),
        ({"unit_cost_kobo": -1}, "lines[0].unit_cost_kobo"),
        ({"unit_cost_kobo": 350.5}, "lines[0].unit_cost_kobo"),
        ({"batch_number": "   "}, "lines[0].batch_number"),
        ({"batch_number": "x" * 51}, "lines[0].batch_number"),
        ({"product_id": "not-a-uuid"}, "lines[0].product_id"),
        ({"expiry_date": "30/11/2028"}, "lines[0].expiry_date"),
        ({"pharmacy_id": MISSING_ID}, "lines[0].pharmacy_id"),
    ],
    ids=[
        "quantity-0", "negative-quantity", "quantity-too-big", "decimal-quantity", "quantity-as-string",
        "negative-cost", "decimal-cost", "blank-batch", "long-batch", "bad-product-id", "bad-date", "pharmacy_id",
    ],
)  # fmt: skip
def test_line_validation(client, db, owner, paracetamol, change, field):
    error = assert_error(receive(client, owner, [line(paracetamol) | change]), 422, "validation_error")

    assert [d["field"] for d in error["details"]] == [field]
    assert counts(db) == (0, 0, 0)


@pytest.mark.parametrize("number_of_lines", [0, 201])
def test_a_receipt_has_1_to_200_lines(client, db, owner, paracetamol, number_of_lines):
    lines = [line(paracetamol, batch_number=f"B{n}") for n in range(number_of_lines)]

    error = assert_error(receive(client, owner, lines), 422, "validation_error")

    assert error["details"][0]["field"] == "lines"
    assert counts(db) == (0, 0, 0)


def test_200_lines_is_fine(client, db, owner, paracetamol):
    lines = [line(paracetamol, batch_number=f"B{n}") for n in range(200)]

    assert receive(client, owner, lines).status_code == 201
    assert counts(db) == (1, 200, 200)


@pytest.mark.parametrize(
    "fields, field",
    [
        ({"pharmacy_id": MISSING_ID}, "pharmacy_id"),
        ({"received_by": MISSING_ID}, "received_by"),
        ({"reference": "x" * 101}, "reference"),
        ({"notes": "   "}, "notes"),
        ({"supplier_id": "not-a-uuid"}, "supplier_id"),
    ],
)
def test_receipt_validation(client, db, owner, paracetamol, fields, field):
    error = assert_error(receive(client, owner, [line(paracetamol)], **fields), 422, "validation_error")

    assert [d["field"] for d in error["details"]] == [field]
    assert counts(db) == (0, 0, 0)


# --- Tenant isolation ------------------------------------------------------------


def test_another_pharmacys_product_is_the_same_422_as_a_missing_one(
    client, db, owner, paracetamol, other_pharmacy, make_product
):
    theirs = make_product(other_pharmacy, "Their Paracetamol")

    other = assert_error(receive(client, owner, [line(paracetamol), line(theirs)]), 422, "validation_error")
    missing = assert_error(
        receive(client, owner, [line(paracetamol), line(paracetamol, product_id=MISSING_ID)]), 422, "validation_error"
    )

    assert (
        other["details"]
        == missing["details"]
        == [{"location": "body", "field": "lines[1].product_id", "message": "Product not found"}]
    )
    assert counts(db) == (0, 0, 0)


def test_another_pharmacys_supplier_is_the_same_422_as_a_missing_one(
    client, db, owner, paracetamol, other_pharmacy, make_supplier
):
    theirs = make_supplier(other_pharmacy, "Their Supplier")

    other = assert_error(
        receive(client, owner, [line(paracetamol)], supplier_id=str(theirs.id)), 422, "validation_error"
    )
    missing = assert_error(receive(client, owner, [line(paracetamol)], supplier_id=MISSING_ID), 422, "validation_error")

    assert other["details"] == missing["details"]
    assert counts(db) == (0, 0, 0)


def test_another_pharmacys_receipt_is_404(client, owner, other_pharmacy, make_user, make_product):
    other_owner = make_user(other_pharmacy, role=Role.OWNER)
    theirs = make_product(other_pharmacy, "Their Product")
    their_receipt = receive(client, other_owner, [line(theirs)]).json()

    response = client.get(f"/api/v1/stock/receipts/{their_receipt['id']}", headers=headers_for(owner))

    assert_error(response, 404, "not_found", "Receipt not found")
    listed = client.get("/api/v1/stock/receipts", headers=headers_for(owner)).json()
    assert (listed["items"], listed["total"]) == ([], 0)


def test_receipt_is_recorded_for_the_callers_pharmacy_and_user(client, db, manager, paracetamol):
    body = receive(client, manager, [line(paracetamol)]).json()

    receipt = db.get(StockReceipt, body["id"])
    assert (receipt.pharmacy_id, receipt.received_by) == (manager.pharmacy_id, manager.id)
    assert body["received_by"]["full_name"] == "Musa Manager"


# --- Roles -----------------------------------------------------------------------


def test_staff_get_403_on_every_receipt_route(client, db, owner, staff, paracetamol):
    receipt = receive(client, owner, [line(paracetamol)]).json()
    headers = headers_for(staff)

    assert_error(
        client.post("/api/v1/stock/receipts", json={"lines": [line(paracetamol)]}, headers=headers), 403, "forbidden"
    )
    assert_error(client.get("/api/v1/stock/receipts", headers=headers), 403, "forbidden")
    assert_error(client.get(f"/api/v1/stock/receipts/{receipt['id']}", headers=headers), 403, "forbidden")
    # Even an invalid body or an unknown id is a 403 first: staff learn nothing
    assert_error(client.post("/api/v1/stock/receipts", json={}, headers=headers), 403, "forbidden")
    assert_error(client.get(f"/api/v1/stock/receipts/{MISSING_ID}", headers=headers), 403, "forbidden")
    assert counts(db) == (1, 1, 1)


@pytest.mark.parametrize("role", [Role.OWNER, Role.MANAGER])
def test_owner_and_manager_can_use_every_receipt_route(client, pharmacy, make_user, paracetamol, role):
    user = make_user(pharmacy, role=role)

    created = receive(client, user, [line(paracetamol)])
    assert created.status_code == 201
    assert client.get("/api/v1/stock/receipts", headers=headers_for(user)).json()["total"] == 1
    response = client.get(f"/api/v1/stock/receipts/{created.json()['id']}", headers=headers_for(user))
    assert response.json() == created.json()


def test_not_logged_in_gets_401(client):
    for method, path in [("POST", "/api/v1/stock/receipts"), ("GET", "/api/v1/stock/receipts")]:
        assert_error(client.request(method, path, json={}), 401, "not_authenticated")


# --- One product query, however many lines ------------------------------------------


def test_products_are_loaded_in_one_query_for_1_or_50_lines(client, engine, owner, pharmacy, make_product):
    products = [make_product(pharmacy, f"Product {n:02d}") for n in range(50)]

    with statements_about(engine, "products") as one_line:
        assert receive(client, owner, [line(products[0])]).status_code == 201
    with statements_about(engine, "products") as fifty_lines:
        assert receive(client, owner, [line(p, batch_number="B2") for p in products]).status_code == 201

    assert len(one_line) == len(fifty_lines)
    # One to check the products, one to build the response with their names
    assert len(fifty_lines) == 2


# --- Reading receipts ------------------------------------------------------------


def test_get_receipt_matches_what_was_created(client, owner, supplier, paracetamol, amoxicillin):
    created = receive(
        client, owner, [line(paracetamol), line(amoxicillin, batch_number="AM2609")], supplier_id=str(supplier.id)
    ).json()

    response = client.get(f"/api/v1/stock/receipts/{created['id']}", headers=headers_for(owner))

    assert response.status_code == 200
    assert response.json() == created


def test_unknown_receipt_is_404(client, owner):
    assert_error(client.get(f"/api/v1/stock/receipts/{MISSING_ID}", headers=headers_for(owner)), 404, "not_found")


@pytest.fixture
def history(client, owner, pharmacy, make_supplier, paracetamol, amoxicillin):
    """Four receipts on different days (Lagos time): returns their ids, oldest first."""
    mainland = make_supplier(pharmacy, "Mainland Pharma")
    eko = make_supplier(pharmacy, "Eko Medical")
    ids = []
    for days_ago, supplier, quantity in [(20, mainland, 10), (10, eko, 20), (5, mainland, 30), (0, None, 40)]:
        when = datetime.now(UTC) - timedelta(days=days_ago, minutes=1)
        fields = {"received_at": when.isoformat()} | ({"supplier_id": str(supplier.id)} if supplier else {})
        response = receive(client, owner, [line(paracetamol, quantity=quantity, unit_cost_kobo=100)], **fields)
        assert response.status_code == 201, response.text
        ids.append(response.json()["id"])
    return {"ids": ids, "mainland": mainland, "eko": eko}


def list_receipts(client, user, **params):
    response = client.get("/api/v1/stock/receipts", headers=headers_for(user), params=params)
    assert response.status_code == 200, response.text
    return response.json()


def test_list_newest_first_with_totals(client, owner, history):
    body = list_receipts(client, owner)

    assert [item["id"] for item in body["items"]] == list(reversed(history["ids"]))
    assert body["total"] == 4
    newest = body["items"][0]
    assert set(newest) == {"id", "supplier", "reference", "received_at", "received_by", "line_count", "total_cost_kobo"}
    assert (newest["line_count"], newest["total_cost_kobo"]) == (1, 4000)
    assert [item["total_cost_kobo"] for item in body["items"]] == [4000, 3000, 2000, 1000]


def test_list_oldest_first(client, owner, history):
    assert [item["id"] for item in list_receipts(client, owner, sort="received_at")["items"]] == history["ids"]


def test_list_paging(client, owner, history):
    first = list_receipts(client, owner, limit=3)
    second = list_receipts(client, owner, limit=3, offset=3)

    assert (first["total"], second["total"]) == (4, 4)
    assert [i["id"] for i in first["items"] + second["items"]] == list(reversed(history["ids"]))


def test_list_filter_by_supplier(client, owner, history):
    body = list_receipts(client, owner, supplier_id=str(history["mainland"].id))

    assert [item["id"] for item in body["items"]] == [history["ids"][2], history["ids"][0]]
    assert body["total"] == 2


def test_list_filter_by_date_range_is_inclusive(client, owner, history):
    def ids(**params):
        return [item["id"] for item in list_receipts(client, owner, **params)["items"]]

    received = [
        datetime.fromisoformat(r["received_at"]).astimezone(service.settings.pharmacy_zone).date()
        for r in list_receipts(client, owner, sort="received_at")["items"]
    ]
    assert ids(received_from=received[1].isoformat(), received_to=received[2].isoformat()) == [
        history["ids"][2],
        history["ids"][1],
    ]
    assert ids(received_from=received[3].isoformat()) == [history["ids"][3]]
    assert ids(received_to=received[0].isoformat()) == [history["ids"][0]]


@pytest.mark.parametrize(
    "params, field",
    [
        ({"received_from": "2026-12-10", "received_to": "2026-12-01"}, "received_to"),
        ({"received_from": "10/12/2026"}, "received_from"),
        ({"sort": "total_cost_kobo"}, "sort"),
        ({"limit": 101}, "limit"),
        ({"supplier_id": "nope"}, "supplier_id"),
    ],
)
def test_list_validation(client, owner, params, field):
    error = assert_error(
        client.get("/api/v1/stock/receipts", headers=headers_for(owner), params=params), 422, "validation_error"
    )

    assert [(d["location"], d["field"]) for d in error["details"]] == [("query", field)]


def test_today_is_the_pharmacys_today():
    # The pharmacies are in Lagos (UTC+1): 23:30 UTC is already tomorrow there
    late_evening_utc = datetime(2026, 12, 16, 23, 30, tzinfo=UTC)

    assert pharmacy_today(late_evening_utc) == date(2026, 12, 17)


def test_a_receipt_uses_the_same_queries_for_1_or_50_lines(client, engine, owner, pharmacy, make_product):
    products = [make_product(pharmacy, f"Product {n:02d}") for n in range(50)]

    with statements_about(engine) as one_line:
        assert receive(client, owner, [line(products[0])]).status_code == 201
    with statements_about(engine) as fifty_lines:
        assert receive(client, owner, [line(p, batch_number="B2") for p in products]).status_code == 201

    # Every table's rows go in with one INSERT, not one per line
    assert len(one_line) == len(fifty_lines)
