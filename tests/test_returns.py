"""Returns: POST /api/v1/sales/{sale_id}/returns, /api/v1/returns, and
quantity_returned on sale lines."""

from datetime import UTC, datetime, time, timedelta

import pytest
from sqlalchemy import func, select

from app.models import Pharmacy, ReturnLine, Role, Sale, SaleReturn, StockMovement
from app.services.stock import pharmacy_today
from tests.helpers import assert_error, assert_unauthorized, headers_for, new_key, run_together, statements_about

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
def other_owner(make_pharmacy, make_user):
    return make_user(make_pharmacy("Other Pharmacy"), role=Role.OWNER)


@pytest.fixture
def paracetamol(pharmacy, make_product):
    return make_product(pharmacy, "Paracetamol 500 mg Tablets", unit="pack", barcode="2012345678903")


@pytest.fixture
def amoxicillin(pharmacy, make_product):
    return make_product(pharmacy, "Amoxicillin Suspension", unit="bottle", selling_price_kobo=185000)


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


def sold(client, user, *lines):
    body = {"payment_method": "cash", "lines": [{"product_id": str(p.id), "quantity": q} for p, q in lines]}
    response = client.post("/api/v1/sales", json=body, headers=headers_for(user) | new_key())
    assert response.status_code == 201, response.text
    return response.json()


def give_back(client, user, sale, *lines, reason="Bought too many; unopened"):
    """lines are (position of the line in the sale, quantity)."""
    body = {
        "reason": reason,
        "lines": [{"sale_line_id": sale["lines"][n]["id"], "quantity": q} for n, q in lines],
    }
    return client.post(f"/api/v1/sales/{sale['id']}/returns", json=body, headers=headers_for(user) | new_key())


def returned(client, user, sale, *lines, **fields):
    response = give_back(client, user, sale, *lines, **fields)
    assert response.status_code == 201, response.text
    return response.json()


def put_back(sale_return, line=0):
    """[(batch_number, quantity), ...] for one line of a return."""
    return [(b["batch_number"], b["quantity"]) for b in sale_return["lines"][line]["batches"]]


def levels(client, user, product):
    body = client.get(f"/api/v1/products/{product.id}", headers=headers_for(user)).json()
    return body["quantity_on_hand"], body["quantity_sellable"]


def batches_left(client, user, product):
    response = client.get(f"/api/v1/products/{product.id}/batches", headers=headers_for(user))
    return {b["batch_number"]: b["quantity_left"] for b in response.json()["items"]}


def sale_lines(client, user, sale):
    return client.get(f"/api/v1/sales/{sale['id']}", headers=headers_for(user)).json()["lines"]


def errors_of(response):
    return [(d["field"], d["message"]) for d in assert_error(response, 422, "validation_error")["details"]]


def saved_counts(db):
    db.expire_all()
    return tuple(db.scalar(select(func.count()).select_from(model)) for model in (SaleReturn, ReturnLine))


@pytest.fixture
def fifteen(client, staff, paracetamol, stock):
    """A staff sale of 15 paracetamol: 12 from PA2503 (expires first), then 3 from PA2611."""
    stock(paracetamol, [("PA2503", days(100), 12), ("PA2611", days(400), 50)])
    sale = sold(client, staff, (paracetamol, 15))
    assert [(a["batch_number"], a["quantity"]) for a in sale["lines"][0]["allocations"]] == [
        ("PA2503", 12),
        ("PA2611", 3),
    ]
    return sale


# --- A return -----------------------------------------------------------------------------------


def test_return_response(client, db, owner, paracetamol, fifteen):
    sale_return = returned(client, owner, fifteen, (0, 4), reason="  Bought too many; unopened  ")

    assert set(sale_return) == {
        "id", "sale_id", "processed_by", "returned_at", "reason", "refund_total_kobo", "lines",
    }  # fmt: skip
    assert sale_return["sale_id"] == fifteen["id"]
    assert sale_return["processed_by"] == {"id": str(owner.id), "full_name": "Ada Owner"}
    assert abs(datetime.fromisoformat(sale_return["returned_at"]) - datetime.now(UTC)) < timedelta(minutes=1)
    assert sale_return["reason"] == "Bought too many; unopened"
    (line,) = sale_return["lines"]
    assert set(line) == {
        "sale_line_id", "product_id", "product_name", "barcode", "unit", "quantity", "unit_price_kobo",
        "refund_kobo", "batches",
    }  # fmt: skip
    assert (line["sale_line_id"], line["product_name"], line["barcode"], line["unit"]) == (
        fifteen["lines"][0]["id"],
        "Paracetamol 500 mg Tablets",
        "2012345678903",
        "pack",
    )
    assert (line["quantity"], line["unit_price_kobo"], line["refund_kobo"]) == (4, 50000, 200000)
    assert set(line["batches"][0]) == {"batch_id", "batch_number", "expiry_date", "quantity"}
    assert sale_return["refund_total_kobo"] == 200000

    # Saved: one return, one line, one returned movement per batch, linked to its line
    assert saved_counts(db) == (1, 1)
    return_line = db.scalar(select(ReturnLine))
    movements = db.scalars(select(StockMovement).where(StockMovement.movement_type == "returned")).all()
    assert sorted((m.quantity, m.return_line_id, m.created_by, m.sale_line_id) for m in movements) == [
        (1, return_line.id, owner.id, None),
        (3, return_line.id, owner.id, None),
    ]
    # Read back identically
    assert client.get(f"/api/v1/returns/{sale_return['id']}", headers=headers_for(owner)).json() == sale_return


def test_stock_goes_back_into_the_batches_it_came_from_last_taken_first(client, owner, paracetamol, fifteen):
    assert levels(client, owner, paracetamol) == (47, 47)

    # The sale took 12 from PA2503 then 3 from PA2611: PA2611's 3 go back first
    first = returned(client, owner, fifteen, (0, 4))
    assert put_back(first) == [("PA2611", 3), ("PA2503", 1)]
    assert batches_left(client, owner, paracetamol) == {"PA2503": 1, "PA2611": 50}
    assert levels(client, owner, paracetamol) == (51, 51)

    # Nothing more is out from PA2611, so the next return goes to PA2503 only
    second = returned(client, owner, fifteen, (0, 2))
    assert put_back(second) == [("PA2503", 2)]
    assert batches_left(client, owner, paracetamol) == {"PA2503": 3, "PA2611": 50}
    assert levels(client, owner, paracetamol) == (53, 53)


def test_returned_stock_can_be_sold_again(client, owner, staff, paracetamol, stock):
    stock(paracetamol, [("PA2611", days(400), 5)])
    sale = sold(client, staff, (paracetamol, 5))
    returned(client, owner, sale, (0, 2))

    again = sold(client, staff, (paracetamol, 2))

    assert again["lines"][0]["allocations"][0]["batch_number"] == "PA2611"
    assert levels(client, owner, paracetamol) == (0, 0)


def test_a_partial_return_then_up_to_the_limit_then_no_more(client, db, owner, manager, paracetamol, fifteen):
    returned(client, owner, fifteen, (0, 5))
    assert sale_lines(client, owner, fifteen)[0]["quantity_returned"] == 5

    # More than is left is refused, naming the line and what can still come back
    assert errors_of(give_back(client, manager, fifteen, (0, 11))) == [
        ("lines[0].quantity", "Only 10 can still be returned: 15 sold, 5 already returned")
    ]
    returned(client, manager, fifteen, (0, 10))
    assert sale_lines(client, owner, fifteen)[0]["quantity_returned"] == 15

    assert errors_of(give_back(client, owner, fifteen, (0, 1))) == [
        ("lines[0].quantity", "Only 0 can still be returned: 15 sold, 15 already returned")
    ]
    assert saved_counts(db) == (2, 2)
    # Everything sold is back where it came from
    assert batches_left(client, owner, paracetamol) == {"PA2503": 12, "PA2611": 50}


def test_an_expired_batch_takes_its_stock_back_but_it_isnt_sellable(
    client, owner, staff, paracetamol, stock, freeze_now
):
    stock(paracetamol, [("PA2412", days(2), 5), ("PA2611", days(400), 10)])
    sale = sold(client, staff, (paracetamol, 3))
    assert levels(client, owner, paracetamol) == (12, 12)

    # Days later PA2412 has expired; the customer brings 3 back
    freeze_now(datetime.combine(days(5), time(12), tzinfo=UTC))
    assert levels(client, owner, paracetamol) == (12, 10)
    sale_return = returned(client, owner, sale, (0, 3))

    assert put_back(sale_return) == [("PA2412", 3)]
    # On the shelf again, but not for sale
    assert levels(client, owner, paracetamol) == (15, 10)


def test_the_refund_is_the_price_paid_not_todays_price(client, owner, staff, paracetamol, stock):
    stock(paracetamol, [("PA2611", days(400), 10)])
    sale = sold(client, staff, (paracetamol, 2))
    response = client.patch(
        f"/api/v1/products/{paracetamol.id}", json={"selling_price_kobo": 90000}, headers=headers_for(owner)
    )
    assert response.status_code == 200

    sale_return = returned(client, owner, sale, (0, 1))

    assert (sale_return["lines"][0]["unit_price_kobo"], sale_return["refund_total_kobo"]) == (50000, 50000)


def test_several_lines_and_their_total(client, owner, staff, paracetamol, amoxicillin, stock):
    stock(paracetamol, [("PA2611", days(400), 10)])
    stock(amoxicillin, [("AM2609", days(200), 5)])
    sale = sold(client, staff, (paracetamol, 4), (amoxicillin, 2))

    # Sent in a different order from the sale: lines keep the order sent
    sale_return = returned(client, owner, sale, (1, 1), (0, 3))

    assert [(line["product_name"], line["refund_kobo"]) for line in sale_return["lines"]] == [
        ("Amoxicillin Suspension", 185000),
        ("Paracetamol 500 mg Tablets", 150000),
    ]
    assert sale_return["refund_total_kobo"] == 335000
    assert [line["quantity_returned"] for line in sale_lines(client, staff, sale)] == [3, 1]


def test_refunds_past_the_integer_limit_are_bigint(client, owner, pharmacy, make_product, stock):
    priciest = make_product(pharmacy, "Very Expensive", selling_price_kobo=2_000_000_000)
    stock(priciest, [("X1", days(400), 3)])
    sale = sold(client, owner, (priciest, 3))

    sale_return = returned(client, owner, sale, (0, 3))

    assert sale_return["refund_total_kobo"] == 6_000_000_000


# --- What can be returned ------------------------------------------------------------------------


def test_lines_must_be_from_this_sale_and_named_once(client, db, owner, staff, paracetamol, fifteen, stock):
    other_sale = sold(client, staff, (paracetamol, 1))
    body = {
        "reason": "Mixed up",
        "lines": [
            {"sale_line_id": fifteen["lines"][0]["id"], "quantity": 1},
            {"sale_line_id": other_sale["lines"][0]["id"], "quantity": 1},
            {"sale_line_id": MISSING_ID, "quantity": 1},
            {"sale_line_id": fifteen["lines"][0]["id"], "quantity": 2},
        ],
    }

    response = client.post(f"/api/v1/sales/{fifteen['id']}/returns", json=body, headers=headers_for(owner) | new_key())

    assert errors_of(response) == [
        ("lines[1].sale_line_id", "This line isn't part of this sale"),
        ("lines[2].sale_line_id", "This line isn't part of this sale"),
        (
            "lines[3].sale_line_id",
            "This sale line is already on lines[0]: send it as one line with the total quantity",
        ),
    ]
    assert saved_counts(db) == (0, 0)


def test_returning_too_many_saves_nothing(client, db, owner, staff, paracetamol, stock):
    stock(paracetamol, [("PA2611", days(400), 10)])
    sale = sold(client, staff, (paracetamol, 2))
    before = levels(client, owner, paracetamol)

    response = give_back(client, owner, sale, (0, 3))

    assert errors_of(response) == [("lines[0].quantity", "Only 2 can still be returned: 2 sold, 0 already returned")]
    assert saved_counts(db) == (0, 0)
    assert levels(client, owner, paracetamol) == before


@pytest.mark.parametrize(
    "change, field",
    [
        ({"reason": "   "}, "reason"),
        ({"reason": "x" * 501}, "reason"),
        ({"reason": None}, "reason"),
        ({"lines": []}, "lines"),
        ({"refund_total_kobo": 1}, "refund_total_kobo"),
        ({"pharmacy_id": MISSING_ID}, "pharmacy_id"),
        ({"processed_by": MISSING_ID}, "processed_by"),
        ({"line": {"quantity": 0}}, "lines[0].quantity"),
        ({"line": {"quantity": "1"}}, "lines[0].quantity"),
        ({"line": {"quantity": 1.5}}, "lines[0].quantity"),
        ({"line": {"refund_kobo": 1}}, "lines[0].refund_kobo"),
        ({"line": {"sale_line_id": "not-a-uuid"}}, "lines[0].sale_line_id"),
    ],
)
def test_invalid_bodies_are_422(client, db, owner, fifteen, change, field):
    line = {"sale_line_id": fifteen["lines"][0]["id"], "quantity": 1} | change.pop("line", {})
    body = {"reason": "Unopened", "lines": [line]} | change

    response = client.post(f"/api/v1/sales/{fifteen['id']}/returns", json=body, headers=headers_for(owner) | new_key())

    assert field in [f for f, _ in errors_of(response)]
    assert saved_counts(db) == (0, 0)


def test_up_to_200_lines(client, owner, make_product, pharmacy, make_receipt):
    products = [make_product(pharmacy, f"Product {n:03d}") for n in range(200)]
    make_receipt(owner, [{"product": p, "quantity": 2} for p in products])
    sale = sold(client, owner, *[(p, 2) for p in products])
    lines = [{"sale_line_id": line["id"], "quantity": 1} for line in sale["lines"]]

    too_many = client.post(
        f"/api/v1/sales/{sale['id']}/returns",
        json={"reason": "Unopened", "lines": [*lines, lines[0]]},
        headers=headers_for(owner) | new_key(),
    )
    assert ("lines", "List should have at most 200 items after validation, not 201") in errors_of(too_many)
    assert len(returned(client, owner, sale, *[(n, 1) for n in range(200)])["lines"]) == 200


# --- Who can return what --------------------------------------------------------------------------


def test_staff_cant_process_or_see_returns(client, db, owner, staff, fifteen):
    sale_return = returned(client, owner, fifteen, (0, 1))

    assert_error(give_back(client, staff, fifteen, (0, 1)), 403, "forbidden")
    assert_error(client.get("/api/v1/returns", headers=headers_for(staff)), 403, "forbidden")
    assert_error(client.get(f"/api/v1/returns/{sale_return['id']}", headers=headers_for(staff)), 403, "forbidden")
    assert saved_counts(db) == (1, 1)
    # Staff still see how much of their sale came back
    assert sale_lines(client, staff, fifteen)[0]["quantity_returned"] == 1


def test_managers_can_process_returns(client, manager, fifteen):
    assert returned(client, manager, fifteen, (0, 1))["processed_by"]["full_name"] == "Musa Manager"


def test_another_pharmacys_sale_or_return_is_404(client, db, owner, other_owner, fifteen):
    sale_return = returned(client, owner, fifteen, (0, 1))

    for sale_id in (fifteen["id"], MISSING_ID):
        response = give_back(client, other_owner, {**fifteen, "id": sale_id}, (0, 1))
        assert_error(response, 404, "not_found", "Sale not found")
    for return_id in (sale_return["id"], MISSING_ID):
        response = client.get(f"/api/v1/returns/{return_id}", headers=headers_for(other_owner))
        assert_error(response, 404, "not_found", "Return not found")
    assert client.get("/api/v1/returns", headers=headers_for(other_owner)).json()["total"] == 0
    assert saved_counts(db) == (1, 1)


def test_returns_need_a_login(client, fifteen):
    assert_unauthorized(client.post(f"/api/v1/sales/{fifteen['id']}/returns", json={}))
    assert_unauthorized(client.get("/api/v1/returns"))


def test_returns_cant_be_changed_through_the_api(client, owner, fifteen):
    sale_return = returned(client, owner, fifteen, (0, 1))

    for method in ("patch", "put", "delete"):
        response = getattr(client, method)(f"/api/v1/returns/{sale_return['id']}", headers=headers_for(owner))
        assert_error(response, 405, "method_not_allowed")


# --- Listing returns ------------------------------------------------------------------------------


def listed(client, user, **params):
    response = client.get("/api/v1/returns", headers=headers_for(user), params=params)
    assert response.status_code == 200, response.text
    return response.json()


def test_return_list_filters_sorting_and_summaries(client, owner, manager, staff, paracetamol, fifteen):
    other_sale = sold(client, staff, (paracetamol, 2))
    first = returned(client, owner, fifteen, (0, 1))
    second = returned(client, manager, other_sale, (0, 2), reason="Wrong strength")

    page = listed(client, owner)
    assert [r["id"] for r in page["items"]] == [second["id"], first["id"]]
    assert page["items"][0] == {key: second[key] for key in second if key != "lines"} | {"line_count": 1}
    assert [r["id"] for r in listed(client, owner, sort="returned_at")["items"]] == [first["id"], second["id"]]
    assert [r["id"] for r in listed(client, owner, sale_id=fifteen["id"])["items"]] == [first["id"]]
    assert listed(client, owner, from_date=TODAY, to_date=TODAY)["total"] == 2
    assert listed(client, owner, from_date=days(1))["total"] == 0
    assert listed(client, owner, to_date=days(-1))["total"] == 0


def test_bad_list_parameters_are_422(client, owner):
    response = client.get(
        "/api/v1/returns", params={"from_date": TODAY, "to_date": days(-1)}, headers=headers_for(owner)
    )
    assert ("to_date", "to_date can't be before from_date") in [
        (d["field"], d["message"]) for d in assert_error(response, 422, "validation_error")["details"]
    ]
    assert_error(
        client.get("/api/v1/returns", params={"sort": "reason"}, headers=headers_for(owner)), 422, "validation_error"
    )


# --- Query counts ------------------------------------------------------------------------------------


def test_a_return_uses_the_same_statements_for_1_or_50_lines(
    client, engine, owner, pharmacy, make_product, make_receipt
):
    products = [make_product(pharmacy, f"Product {n:02d}") for n in range(50)]
    # Two batches each, so every line was sold from two batches and goes back into two
    make_receipt(
        owner,
        [{"product": p, "quantity": 1, "batch_number": "A", "expiry_date": days(30)} for p in products]
        + [{"product": p, "quantity": 5, "batch_number": "B", "expiry_date": days(60)} for p in products],
    )
    one = sold(client, owner, (products[0], 3))
    fifty = sold(client, owner, *[(p, 3) for p in products[1:]], (products[0], 3))

    with statements_about(engine) as for_one:
        assert put_back(returned(client, owner, one, (0, 3))) == [("B", 2), ("A", 1)]
    with statements_about(engine) as for_fifty:
        assert len(returned(client, owner, fifty, *[(n, 3) for n in range(50)])["lines"]) == 50

    assert len(for_one) == len(for_fifty)
    # Only the sale is locked, in one statement
    locks = [s for s in for_fifty if "FOR UPDATE" in s]
    assert len(locks) == 1 and "FROM sales" in locks[0]


def test_reading_returns_and_sales_use_the_same_statements_for_1_or_50(
    client, engine, owner, pharmacy, make_product, make_receipt
):
    products = [make_product(pharmacy, f"Product {n:02d}") for n in range(50)]
    make_receipt(owner, [{"product": p, "quantity": 10} for p in products])
    small = sold(client, owner, (products[0], 2))
    big = sold(client, owner, *[(p, 2) for p in products])
    one = returned(client, owner, small, (0, 1))
    fifty = returned(client, owner, big, *[(n, 1) for n in range(50)])

    counts = []
    for path in (f"/api/v1/returns/{one['id']}", f"/api/v1/returns/{fifty['id']}"):
        with statements_about(engine) as seen:
            client.get(path, headers=headers_for(owner))
        counts.append(len(seen))
    for path in (f"/api/v1/sales/{small['id']}", f"/api/v1/sales/{big['id']}"):
        with statements_about(engine) as seen:
            client.get(path, headers=headers_for(owner))
        counts.append(len(seen))

    assert counts[0] == counts[1] and counts[2] == counts[3]


def test_quantities_returned_dont_mix_between_sales_or_pharmacies(
    client, db, owner, staff, other_owner, paracetamol, make_product, stock, make_receipt
):
    theirs = make_product(db.get(Pharmacy, other_owner.pharmacy_id), "Paracetamol 500 mg Tablets")
    make_receipt(other_owner, [{"product": theirs, "quantity": 10}])
    their_sale = sold(client, other_owner, (theirs, 5))
    returned(client, other_owner, their_sale, (0, 5))
    stock(paracetamol, [("PA2611", days(400), 10)])
    first, second = sold(client, staff, (paracetamol, 3)), sold(client, staff, (paracetamol, 3))
    returned(client, owner, first, (0, 3))

    assert sale_lines(client, owner, second)[0]["quantity_returned"] == 0
    assert errors_of(give_back(client, owner, first, (0, 1))) == [
        ("lines[0].quantity", "Only 0 can still be returned: 3 sold, 3 already returned")
    ]


# --- Two returns at once ------------------------------------------------------------------------


def test_two_returns_of_the_same_line_at_once_cant_exceed_what_was_sold(
    client, session_factory, db, owner, manager, paracetamol, fifteen
):
    """Both returns start together, held at the sale's row lock. Whichever
    gets it first returns 10; the other then sees that and is refused,
    instead of both seeing 15 returnable and returning 20 between them."""

    def hold(gate):
        gate.execute(select(Sale.id).where(Sale.id == fifteen["id"]).with_for_update())

    responses = run_together(
        session_factory,
        hold,
        [lambda user=user: give_back(client, user, fifteen, (0, 10)) for user in (owner, manager)],
    )

    assert sorted(r.status_code for r in responses) == [201, 422]
    (refused,) = [r for r in responses if r.status_code == 422]
    assert errors_of(refused) == [("lines[0].quantity", "Only 5 can still be returned: 15 sold, 10 already returned")]
    assert saved_counts(db) == (1, 1)
    assert sale_lines(client, owner, fifteen)[0]["quantity_returned"] == 10
