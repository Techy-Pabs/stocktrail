"""Selling: /api/v1/sales, first expired first out (FEFO) allocation, and
quantity_sellable on products and batches."""

from datetime import UTC, datetime, time, timedelta

import pytest
from sqlalchemy import func, select

from app.models import Customer, Pharmacy, Role, Sale, SaleLine, StockMovement
from app.services.stock import pharmacy_today, stock_levels
from tests.helpers import assert_error, assert_unauthorized, headers_for, new_key, statements_about

TODAY = pharmacy_today()
MISSING_ID = "00000000-0000-0000-0000-000000000000"


def days(n):
    return TODAY + timedelta(days=n)


@pytest.fixture
def pharmacy(make_pharmacy):
    return make_pharmacy("Ada Pharmacy")


@pytest.fixture
def owner(pharmacy, make_user):
    return make_user(pharmacy, role=Role.OWNER, full_name="Ada Owner")


@pytest.fixture
def manager(pharmacy, make_user):
    return make_user(pharmacy, role=Role.MANAGER, full_name="Musa Manager")


@pytest.fixture
def staff(pharmacy, make_user):
    return make_user(pharmacy, role=Role.STAFF, full_name="Tunde Staff")


@pytest.fixture
def other_staff(pharmacy, make_user):
    return make_user(pharmacy, role=Role.STAFF, full_name="Bisi Staff")


@pytest.fixture
def other_pharmacy(make_pharmacy):
    return make_pharmacy("Other Pharmacy")


@pytest.fixture
def other_owner(other_pharmacy, make_user):
    return make_user(other_pharmacy, role=Role.OWNER)


@pytest.fixture
def paracetamol(pharmacy, make_product):
    return make_product(pharmacy, "Paracetamol 500 mg Tablets", unit="pack", barcode="2012345678903")


@pytest.fixture
def amoxicillin(pharmacy, make_product):
    return make_product(pharmacy, "Amoxicillin Suspension", unit="bottle", selling_price_kobo=185000)


@pytest.fixture
def customer(db, pharmacy):
    customer = Customer(pharmacy_id=pharmacy.id, full_name="Chidinma Eze")
    db.add(customer)
    db.commit()
    return customer


@pytest.fixture
def stock(owner, make_receipt):
    """stock(product, [(batch_number, expiry_date, quantity), ...], days_ago=0) -> receives them."""

    def _stock(product, batches, days_ago=0):
        return make_receipt(
            owner,
            [
                {"product": product, "batch_number": number, "expiry_date": expiry, "quantity": quantity}
                for number, expiry, quantity in batches
            ],
            received_at=datetime.now(UTC) - timedelta(days=days_ago),
        )

    return _stock


def sell(client, user, *lines, **fields):
    body = {"payment_method": "cash", "lines": [{"product_id": str(p.id), "quantity": q} for p, q in lines]}
    return client.post("/api/v1/sales", json=body | fields, headers=headers_for(user) | new_key())


def sold(client, user, *lines, **fields):
    response = sell(client, user, *lines, **fields)
    assert response.status_code == 201, response.text
    return response.json()


def taken(sale, line=0):
    """[(batch_number, quantity), ...] for one line of a sale."""
    return [(a["batch_number"], a["quantity"]) for a in sale["lines"][line]["allocations"]]


def batch_list(client, user, product, **params):
    response = client.get(f"/api/v1/products/{product.id}/batches", headers=headers_for(user), params=params)
    assert response.status_code == 200, response.text
    return [(b["batch_number"], b["quantity_left"], b["sellable"]) for b in response.json()["items"]]


def product_levels(client, user, product):
    body = client.get(f"/api/v1/products/{product.id}", headers=headers_for(user)).json()
    return body["quantity_on_hand"], body["quantity_sellable"]


def saved_counts(db):
    return tuple(db.scalar(select(func.count()).select_from(model)) for model in (Sale, SaleLine, StockMovement))


# --- A sale ---------------------------------------------------------------------------


def test_sale_response(client, db, staff, customer, paracetamol, amoxicillin, stock):
    stock(paracetamol, [("PA2611", days(400), 50)])
    stock(amoxicillin, [("AM2609", days(200), 24)])

    sale = sold(client, staff, (paracetamol, 3), (amoxicillin, 1), customer_id=str(customer.id), payment_method="pos")

    assert set(sale) == {"id", "customer", "sold_by", "payment_method", "sold_at", "total_kobo", "lines"}
    assert sale["customer"] == {"id": str(customer.id), "full_name": "Chidinma Eze"}
    assert sale["sold_by"] == {"id": str(staff.id), "full_name": "Tunde Staff"}
    assert sale["payment_method"] == "pos"
    assert abs(datetime.fromisoformat(sale["sold_at"]) - datetime.now(UTC)) < timedelta(minutes=1)
    first, second = sale["lines"]
    assert set(first) == {
        "id", "product_id", "product_name", "barcode", "unit", "quantity", "unit_price_kobo", "line_total_kobo",
        "quantity_returned", "allocations",
    }  # fmt: skip
    assert first["quantity_returned"] == 0
    assert (first["product_name"], first["barcode"], first["unit"]) == (
        "Paracetamol 500 mg Tablets",
        "2012345678903",
        "pack",
    )
    assert (first["quantity"], first["unit_price_kobo"], first["line_total_kobo"]) == (3, 50000, 150000)
    assert set(first["allocations"][0]) == {"batch_id", "batch_number", "expiry_date", "quantity"}
    assert first["allocations"][0]["expiry_date"] == days(400).isoformat()
    assert (second["product_name"], second["line_total_kobo"]) == ("Amoxicillin Suspension", 185000)
    assert sale["total_kobo"] == 335000

    # Saved: one sale, two lines, one sold movement per batch used, linked to its line
    assert saved_counts(db)[:2] == (1, 2)
    movements = db.scalars(select(StockMovement).where(StockMovement.movement_type == "sold")).all()
    lines = {line.product_id: line.id for line in db.scalars(select(SaleLine))}
    assert {(m.product_id, m.quantity, m.sale_line_id, m.created_by) for m in movements} == {
        (paracetamol.id, -3, lines[paracetamol.id], staff.id),
        (amoxicillin.id, -1, lines[amoxicillin.id], staff.id),
    }
    # Read back identically
    assert client.get(f"/api/v1/sales/{sale['id']}", headers=headers_for(staff)).json() == sale


def test_stock_goes_down(client, staff, paracetamol, stock):
    stock(paracetamol, [("PA2611", days(400), 50)])

    sold(client, staff, (paracetamol, 8))

    assert product_levels(client, staff, paracetamol) == (42, 42)


# --- FEFO allocation ------------------------------------------------------------------------


def test_a_sale_draws_from_several_batches_soonest_expiry_first(client, staff, paracetamol, stock):
    # Received in an order that matches neither expiry
    stock(paracetamol, [("LATE", days(300), 5), ("NEVER", None, 5), ("SOON", days(30), 4), ("MID", days(100), 3)])

    first = sold(client, staff, (paracetamol, 10))
    assert taken(first) == [("SOON", 4), ("MID", 3), ("LATE", 3)]

    # Batches without an expiry date are only used once the rest are gone
    second = sold(client, staff, (paracetamol, 7))
    assert taken(second) == [("LATE", 2), ("NEVER", 5)]
    assert product_levels(client, staff, paracetamol) == (0, 0)


def test_same_expiry_takes_the_oldest_received_first(client, staff, paracetamol, stock):
    stock(paracetamol, [("NEWER", days(60), 5)], days_ago=1)
    stock(paracetamol, [("OLDER", days(60), 5)], days_ago=20)

    assert taken(sold(client, staff, (paracetamol, 7))) == [("OLDER", 5), ("NEWER", 2)]


def test_expired_and_expiring_today_batches_are_never_sold(client, staff, paracetamol, stock, freeze_now):
    stock(paracetamol, [("GONE", days(3), 4), ("TODAY", days(5), 6), ("GOOD", days(10), 5), ("NEVER", None, 2)])
    # Ten past midnight in Lagos on the day TODAY expires (23:10 UTC the day before)
    freeze_now(datetime.combine(days(4), time(23, 10), tzinfo=UTC))

    # Expired and expiring-today stock is still on the shelf, but not sellable
    assert product_levels(client, staff, paracetamol) == (17, 7)
    assert batch_list(client, staff, paracetamol) == [
        ("GONE", 4, False),
        ("TODAY", 6, False),
        ("GOOD", 5, True),
        ("NEVER", 2, True),
    ]

    assert taken(sold(client, staff, (paracetamol, 6))) == [("GOOD", 5), ("NEVER", 1)]
    response = sell(client, staff, (paracetamol, 2))
    assert assert_error(response, 409, "insufficient_stock")["details"] == [
        {"field": "lines[0].quantity", "product_id": str(paracetamol.id), "requested": 2, "available": 1}
    ]
    assert product_levels(client, staff, paracetamol) == (11, 1)


def test_the_day_before_expiry_is_still_sellable(client, staff, paracetamol, stock, freeze_now):
    stock(paracetamol, [("PA2611", days(5), 6)])
    # 23:59 in Lagos on the day before expiry
    freeze_now(datetime.combine(days(4), time(22, 59), tzinfo=UTC))

    assert product_levels(client, staff, paracetamol) == (6, 6)
    assert taken(sold(client, staff, (paracetamol, 6))) == [("PA2611", 6)]


def test_a_batch_emptied_by_a_sale_leaves_the_in_stock_list(client, staff, paracetamol, stock):
    stock(paracetamol, [("FIRST", days(30), 4), ("SECOND", days(60), 10)])

    sold(client, staff, (paracetamol, 4))

    assert batch_list(client, staff, paracetamol) == [("SECOND", 10, True)]
    assert batch_list(client, staff, paracetamol, in_stock=False) == [("FIRST", 0, False), ("SECOND", 10, True)]


def test_sellable_quantity_matches_the_sellable_batches(db, client, staff, owner, paracetamol, stock, freeze_now):
    """The sellable rule is written once for SQL (product totals) and once in
    Python (each batch's flag): they must agree."""
    stock(paracetamol, [("A", days(1), 3), ("B", days(2), 4), ("C", days(3), 5), ("D", None, 6), ("E", days(9), 7)])
    sold(client, staff, (paracetamol, 3))  # empties A
    for day in range(0, 5):
        freeze_now(datetime.combine(days(day), time(12), tzinfo=UTC))
        flagged = sum(
            quantity for _, quantity, sellable in batch_list(client, staff, paracetamol, in_stock=False) if sellable
        )
        assert stock_levels(db, owner.pharmacy_id, [paracetamol.id])[paracetamol.id].sellable == flagged
        assert product_levels(client, staff, paracetamol)[1] == flagged


# --- Not enough stock ------------------------------------------------------------------------


def test_insufficient_stock_lists_every_short_line_and_saves_nothing(
    client, db, staff, paracetamol, amoxicillin, make_product, pharmacy, stock
):
    gauze = make_product(pharmacy, "Gauze Roll")
    stock(paracetamol, [("PA1", days(30), 5), ("PA2", days(60), 5)])
    stock(amoxicillin, [("AM1", days(30), 3)])
    before = saved_counts(db)

    response = sell(client, staff, (paracetamol, 11), (gauze, 1), (amoxicillin, 3))

    error = assert_error(response, 409, "insufficient_stock")
    assert error["details"] == [
        {"field": "lines[0].quantity", "product_id": str(paracetamol.id), "requested": 11, "available": 10},
        {"field": "lines[1].quantity", "product_id": str(gauze.id), "requested": 1, "available": 0},
    ]
    # The line that could have been filled wasn't sold either
    assert saved_counts(db) == before
    assert product_levels(client, staff, paracetamol) == (10, 10)
    assert product_levels(client, staff, amoxicillin) == (3, 3)


# --- Prices and money -----------------------------------------------------------------------


def test_the_price_is_copied_onto_the_sale(client, staff, owner, paracetamol, stock):
    stock(paracetamol, [("PA2611", days(400), 50)])
    sale = sold(client, staff, (paracetamol, 2))

    response = client.patch(
        f"/api/v1/products/{paracetamol.id}", json={"selling_price_kobo": 99000}, headers=headers_for(owner)
    )
    assert response.status_code == 200

    assert client.get(f"/api/v1/sales/{sale['id']}", headers=headers_for(staff)).json() == sale
    assert sale["lines"][0]["unit_price_kobo"] == 50000
    assert sold(client, staff, (paracetamol, 1))["lines"][0]["unit_price_kobo"] == 99000


def test_totals_above_the_integer_limit_are_saved_as_bigint(client, db, owner, pharmacy, make_product, stock):
    # 1.5 billion kobo (15 million naira) each: two make 3 billion kobo, past 2,147,483,647
    scanner = make_product(pharmacy, "Hospital ultrasound scanner", selling_price_kobo=1_500_000_000)
    stock(scanner, [("US-01", None, 3)])

    sale = sold(client, owner, (scanner, 2))

    assert sale["lines"][0]["line_total_kobo"] == sale["total_kobo"] == 3_000_000_000
    assert client.get(f"/api/v1/sales/{sale['id']}", headers=headers_for(owner)).json()["total_kobo"] == 3_000_000_000
    assert db.scalar(select(Sale.total_kobo)) == 3_000_000_000
    assert db.scalar(select(SaleLine.line_total_kobo)) == 3_000_000_000


# --- Request checks ---------------------------------------------------------------------------


def errors_of(response):
    return [(d["field"], d["message"]) for d in assert_error(response, 422, "validation_error")["details"]]


def test_product_problems_name_the_line(
    client, db, staff, paracetamol, amoxicillin, make_product, pharmacy, other_pharmacy, stock
):
    stock(paracetamol, [("PA2611", days(400), 50)])
    archived = make_product(pharmacy, "Old Syrup", is_active=False)
    theirs = make_product(other_pharmacy, "Their Paracetamol")
    before = saved_counts(db)

    body = {
        "payment_method": "cash",
        "lines": [
            {"product_id": str(paracetamol.id), "quantity": 1},
            {"product_id": str(theirs.id), "quantity": 1},
            {"product_id": MISSING_ID, "quantity": 1},
            {"product_id": str(archived.id), "quantity": 1},
            {"product_id": str(paracetamol.id), "quantity": 2},
        ],
    }
    response = client.post("/api/v1/sales", json=body, headers=headers_for(staff) | new_key())

    assert errors_of(response) == [
        ("lines[4].product_id", "This product is already on lines[0]: send it as one line with the total quantity"),
        # Another pharmacy's product looks exactly like one that doesn't exist
        ("lines[1].product_id", "Product not found"),
        ("lines[2].product_id", "Product not found"),
        ("lines[3].product_id", "This product is archived; restore it to sell it"),
    ]
    assert saved_counts(db) == before


def test_customer_must_be_active_and_in_your_pharmacy(
    client, db, staff, paracetamol, customer, other_pharmacy, pharmacy, stock
):
    stock(paracetamol, [("PA2611", days(400), 50)])
    theirs = Customer(pharmacy_id=other_pharmacy.id, full_name="Their Customer")
    archived = Customer(pharmacy_id=pharmacy.id, full_name="Gone Away", is_active=False)
    db.add_all([theirs, archived])
    db.commit()

    for customer_id, message in [
        (theirs.id, "Customer not found"),
        (MISSING_ID, "Customer not found"),
        (archived.id, "This customer is archived; restore them to sell to them"),
    ]:
        assert errors_of(sell(client, staff, (paracetamol, 1), customer_id=str(customer_id))) == [
            ("customer_id", message)
        ]
    assert (
        sold(client, staff, (paracetamol, 1), customer_id=str(customer.id))["customer"]["full_name"] == "Chidinma Eze"
    )


@pytest.mark.parametrize(
    "change, field",
    [
        ({"sold_at": "2026-01-01T10:00:00Z"}, "sold_at"),
        ({"sold_by": MISSING_ID}, "sold_by"),
        ({"pharmacy_id": MISSING_ID}, "pharmacy_id"),
        ({"total_kobo": 1}, "total_kobo"),
        ({"payment_method": "cheque"}, "payment_method"),
        ({"lines": []}, "lines"),
        ({"line": {"unit_price_kobo": 1}}, "lines[0].unit_price_kobo"),
        ({"line": {"quantity": 0}}, "lines[0].quantity"),
        ({"line": {"quantity": 100_001}}, "lines[0].quantity"),
        ({"line": {"quantity": "2"}}, "lines[0].quantity"),
        ({"line": {"quantity": 1.5}}, "lines[0].quantity"),
    ],
)
def test_invalid_bodies_are_422(client, db, staff, paracetamol, stock, change, field):
    stock(paracetamol, [("PA2611", days(400), 50)])
    line = {"product_id": str(paracetamol.id), "quantity": 1} | change.pop("line", {})
    body = {"payment_method": "cash", "lines": [line]} | change

    response = client.post("/api/v1/sales", json=body, headers=headers_for(staff) | new_key())

    assert field in [f for f, _ in errors_of(response)]
    assert saved_counts(db)[0] == 0


def test_up_to_200_lines(client, staff, make_product, pharmacy, make_receipt, owner):
    products = [make_product(pharmacy, f"Product {n:03d}") for n in range(201)]
    make_receipt(owner, [{"product": p, "quantity": 1} for p in products[:200]])

    assert ("lines", "List should have at most 200 items after validation, not 201") in errors_of(
        sell(client, staff, *[(p, 1) for p in products])
    )
    assert len(sold(client, staff, *[(p, 1) for p in products[:200]])["lines"]) == 200


def test_selling_needs_a_login(client):
    assert_unauthorized(client.post("/api/v1/sales", json={}))
    assert_unauthorized(client.get("/api/v1/sales"))


def test_sales_cant_be_changed_through_the_api(client, owner, paracetamol, stock):
    stock(paracetamol, [("PA2611", days(400), 50)])
    sale = sold(client, owner, (paracetamol, 1))

    for method in ("patch", "put", "delete"):
        response = getattr(client, method)(f"/api/v1/sales/{sale['id']}", headers=headers_for(owner))
        assert_error(response, 405, "method_not_allowed")


# --- Who sees which sales -------------------------------------------------------------------------


@pytest.fixture
def three_sales(client, staff, other_staff, manager, paracetamol, customer, stock):
    """One sale each by staff (to the customer, cash), other_staff (pos) and manager (transfer)."""
    stock(paracetamol, [("PA2611", days(400), 50)])
    return {
        "staff": sold(client, staff, (paracetamol, 1), customer_id=str(customer.id)),
        "other_staff": sold(client, other_staff, (paracetamol, 2), payment_method="pos"),
        "manager": sold(client, manager, (paracetamol, 3), payment_method="transfer"),
    }


def listed(client, user, **params):
    response = client.get("/api/v1/sales", headers=headers_for(user), params=params)
    assert response.status_code == 200, response.text
    return response.json()


def ids(page):
    return [item["id"] for item in page["items"]]


def test_staff_see_only_their_own_sales(client, staff, other_staff, three_sales):
    assert ids(listed(client, staff)) == [three_sales["staff"]["id"]]
    assert listed(client, staff)["total"] == 1
    # Asking for someone else's sales doesn't get round it
    assert ids(listed(client, staff, sold_by=other_staff.id)) == []

    response = client.get(f"/api/v1/sales/{three_sales['other_staff']['id']}", headers=headers_for(staff))
    assert_error(response, 404, "not_found", "Sale not found")
    response = client.get(f"/api/v1/sales/{three_sales['staff']['id']}", headers=headers_for(staff))
    assert response.status_code == 200


def test_owners_and_managers_see_every_sale(client, owner, manager, three_sales):
    newest_first = [three_sales[name]["id"] for name in ("manager", "other_staff", "staff")]
    for user in (owner, manager):
        page = listed(client, user)
        assert ids(page) == newest_first
        assert page["total"] == 3
        for sale in three_sales.values():
            assert client.get(f"/api/v1/sales/{sale['id']}", headers=headers_for(user)).status_code == 200


def test_another_pharmacys_sales_are_invisible(client, other_owner, three_sales, customer, staff):
    assert listed(client, other_owner) == {"items": [], "total": 0, "limit": 20, "offset": 0}
    for params in ({"customer_id": customer.id}, {"sold_by": staff.id}):
        assert listed(client, other_owner, **params)["total"] == 0
    for sale in three_sales.values():
        response = client.get(f"/api/v1/sales/{sale['id']}", headers=headers_for(other_owner))
        assert_error(response, 404, "not_found", "Sale not found")


def test_selling_another_pharmacys_customer_or_product_is_refused(
    client, other_owner, customer, paracetamol, other_pharmacy, make_product, make_receipt
):
    theirs = make_product(other_pharmacy, "Their Paracetamol")
    make_receipt(other_owner, [{"product": theirs, "quantity": 5}])

    response = sell(client, other_owner, (paracetamol, 1), customer_id=str(customer.id))

    assert errors_of(response) == [("lines[0].product_id", "Product not found"), ("customer_id", "Customer not found")]


def test_sale_list_filters_sorting_and_summaries(client, owner, staff, manager, customer, three_sales):
    page = listed(client, owner, customer_id=customer.id)
    assert ids(page) == [three_sales["staff"]["id"]]
    assert page["items"][0] == {
        "id": three_sales["staff"]["id"],
        "customer": {"id": str(customer.id), "full_name": "Chidinma Eze"},
        "sold_by": {"id": str(staff.id), "full_name": "Tunde Staff"},
        "payment_method": "cash",
        "sold_at": three_sales["staff"]["sold_at"],
        "total_kobo": 50000,
        "line_count": 1,
    }
    assert ids(listed(client, owner, sold_by=manager.id)) == [three_sales["manager"]["id"]]
    assert ids(listed(client, owner, payment_method="pos")) == [three_sales["other_staff"]["id"]]
    oldest_first = [three_sales[name]["id"] for name in ("staff", "other_staff", "manager")]
    assert ids(listed(client, owner, sort="sold_at")) == oldest_first
    assert ids(listed(client, owner, sort="sold_at", limit=1, offset=1)) == oldest_first[1:2]


def test_sale_list_dates_are_lagos_days(client, owner, three_sales):
    today = pharmacy_today()
    assert listed(client, owner, from_date=today, to_date=today)["total"] == 3
    assert listed(client, owner, to_date=today - timedelta(days=1))["total"] == 0
    assert listed(client, owner, from_date=today + timedelta(days=1))["total"] == 0
    assert listed(client, owner, from_date="0001-01-01", to_date="9999-12-31")["total"] == 3
    response = client.get(
        "/api/v1/sales", params={"from_date": today, "to_date": today - timedelta(days=1)}, headers=headers_for(owner)
    )
    assert errors_of(response) == [("to_date", "to_date can't be before from_date")]


@pytest.mark.parametrize("params", [{"payment_method": "cheque"}, {"sort": "total_kobo"}, {"sold_by": "me"}])
def test_bad_list_parameters_are_422(client, owner, params):
    assert_error(client.get("/api/v1/sales", params=params, headers=headers_for(owner)), 422, "validation_error")


def test_sold_stock_shows_in_the_ledger(client, owner, staff, paracetamol, stock):
    stock(paracetamol, [("PA1", days(30), 2), ("PA2", days(60), 5)])
    sold(client, staff, (paracetamol, 4))

    rows = client.get("/api/v1/stock/movements", params={"movement_type": "sold"}, headers=headers_for(owner)).json()[
        "items"
    ]
    assert sorted((row["batch_number"], row["quantity"], row["created_by"]["id"]) for row in rows) == [
        ("PA1", -2, str(staff.id)),
        ("PA2", -2, str(staff.id)),
    ]


# --- Query counts --------------------------------------------------------------------------------


def test_a_sale_uses_the_same_queries_for_1_or_50_lines(
    client, engine, staff, owner, pharmacy, make_product, make_receipt
):
    products = [make_product(pharmacy, f"Product {n:02d}") for n in range(50)]
    # Two batches each, so every line is split across batches
    make_receipt(
        owner,
        [{"product": p, "quantity": 1, "batch_number": "A", "expiry_date": days(30)} for p in products]
        + [{"product": p, "quantity": 5, "batch_number": "B", "expiry_date": days(60)} for p in products],
    )

    with statements_about(engine) as for_one:
        assert sold(client, staff, (products[0], 3))["lines"][0]["allocations"][1]["quantity"] == 2
    with statements_about(engine) as for_fifty:
        assert len(sold(client, staff, *[(p, 3) for p in products[1:]], (products[0], 1))["lines"]) == 50

    assert len(for_one) == len(for_fifty)
    # Products are locked in one statement, in id order
    locks = [s for s in for_fifty if "FOR UPDATE" in s]
    assert len(locks) == 1 and "ORDER BY products.id" in locks[0]


def test_reading_and_listing_sales_use_the_same_queries_for_1_or_50(
    client, engine, owner, pharmacy, make_product, make_receipt
):
    products = [make_product(pharmacy, f"Product {n:02d}") for n in range(50)]
    make_receipt(owner, [{"product": p, "quantity": 100} for p in products])
    one = sold(client, owner, (products[0], 1))
    fifty = sold(client, owner, *[(p, 1) for p in products])
    for _ in range(48):
        sold(client, owner, (products[0], 1))

    with statements_about(engine) as read_one:
        client.get(f"/api/v1/sales/{one['id']}", headers=headers_for(owner))
    with statements_about(engine) as read_fifty:
        client.get(f"/api/v1/sales/{fifty['id']}", headers=headers_for(owner))
    with statements_about(engine) as list_one:
        assert len(listed(client, owner, limit=1)["items"]) == 1
    with statements_about(engine) as list_fifty:
        assert len(listed(client, owner, limit=50)["items"]) == 50

    assert len(read_one) == len(read_fifty)
    assert len(list_one) == len(list_fifty)


def test_quantities_dont_mix_between_pharmacies(
    client, db, staff, other_owner, paracetamol, make_product, stock, make_receipt
):
    theirs = make_product(db.get(Pharmacy, other_owner.pharmacy_id), "Paracetamol 500 mg Tablets")
    make_receipt(other_owner, [{"product": theirs, "quantity": 500}])
    stock(paracetamol, [("PA2611", days(400), 5)])

    response = sell(client, staff, (paracetamol, 6))

    assert assert_error(response, 409, "insufficient_stock")["details"][0]["available"] == 5
