"""Part 3: quantities from the ledger, computed as SUM(quantity) over
stock_movements, tested directly against the service functions."""

from datetime import timedelta

import pytest
from sqlalchemy import event

from app.models import Role
from app.services.stock import batch_quantities, pharmacy_today, quantities_on_hand, quantity_on_hand

TODAY = pharmacy_today()


@pytest.fixture
def pharmacy(make_pharmacy):
    return make_pharmacy("Ada Pharmacy")


@pytest.fixture
def owner(pharmacy, make_user):
    return make_user(pharmacy, role=Role.OWNER)


@pytest.fixture
def products(pharmacy, make_product):
    return [make_product(pharmacy, f"Product {n}") for n in range(3)]


def test_nothing_received_is_zero(db, owner, products):
    assert quantity_on_hand(db, owner.pharmacy_id, products[0].id) == 0
    assert quantities_on_hand(db, owner.pharmacy_id, [p.id for p in products]) == {p.id: 0 for p in products}
    assert batch_quantities(db, owner.pharmacy_id, products[0].id) == []


def test_quantity_is_the_sum_of_every_movement(db, owner, products, make_receipt, add_movement):
    product = products[0]
    receipt = make_receipt(owner, [{"product": product, "quantity": 100}])
    batch_id = receipt["lines"][0]["batch_id"]

    for movement_type, quantity in [("sold", -30), ("returned", 2), ("written_off", -5), ("adjusted", -1)]:
        add_movement(batch_id, product.id, owner.pharmacy_id, owner.id, movement_type, quantity)

    assert quantity_on_hand(db, owner.pharmacy_id, product.id) == 100 - 30 + 2 - 5 - 1


def test_many_products_in_one_query(db, engine, owner, products, make_receipt):
    make_receipt(owner, [{"product": products[0], "quantity": 10}, {"product": products[1], "quantity": 20}])
    make_receipt(owner, [{"product": products[0], "quantity": 5, "batch_number": "PA2612"}])
    statements = []

    def record(conn, cursor, statement, *args):
        statements.append(statement)

    event.listen(engine, "before_cursor_execute", record)
    try:
        result = quantities_on_hand(db, owner.pharmacy_id, [p.id for p in products])
    finally:
        event.remove(engine, "before_cursor_execute", record)

    assert result == {products[0].id: 15, products[1].id: 20, products[2].id: 0}
    assert len(statements) == 1


def test_no_products_asked_for_runs_no_query(db, owner):
    assert quantities_on_hand(db, owner.pharmacy_id, []) == {}


def test_quantities_only_count_the_given_pharmacy(db, owner, products, make_receipt, make_pharmacy):
    make_receipt(owner, [{"product": products[0], "quantity": 10}])
    other = make_pharmacy("Other Pharmacy")

    assert quantity_on_hand(db, other.id, products[0].id) == 0
    assert quantities_on_hand(db, other.id, [products[0].id]) == {products[0].id: 0}
    assert batch_quantities(db, other.id, products[0].id) == []


def test_quantity_left_per_batch_soonest_expiry_first(db, owner, products, make_receipt, add_movement):
    product = products[0]
    receipt = make_receipt(
        owner,
        [
            {"product": product, "quantity": 10, "batch_number": "LATE", "expiry_date": TODAY + timedelta(days=400)},
            {"product": product, "quantity": 20, "batch_number": "NEVER", "expiry_date": None},
            {"product": product, "quantity": 30, "batch_number": "SOON", "expiry_date": TODAY + timedelta(days=30)},
        ],
    )
    late, never, soon = (line["batch_id"] for line in receipt["lines"])
    add_movement(soon, product.id, owner.pharmacy_id, owner.id, "sold", -30)
    add_movement(late, product.id, owner.pharmacy_id, owner.id, "sold", -4)

    batches = batch_quantities(db, owner.pharmacy_id, product.id)

    # Soonest expiry first, batches that never expire last; the empty batch is still listed
    assert [(b.batch_number, b.quantity) for b in batches] == [("SOON", 0), ("LATE", 6), ("NEVER", 20)]
    assert batches[0].expiry_date == TODAY + timedelta(days=30)
    assert [b.batch_number for b in batch_quantities(db, owner.pharmacy_id, product.id, in_stock_only=True)] == [
        "LATE",
        "NEVER",
    ]
    assert sum(b.quantity for b in batches) == quantity_on_hand(db, owner.pharmacy_id, product.id) == 26


def test_batches_of_other_products_are_not_included(db, owner, products, make_receipt):
    make_receipt(owner, [{"product": products[0], "quantity": 10}, {"product": products[1], "quantity": 99}])

    assert [b.quantity for b in batch_quantities(db, owner.pharmacy_id, products[0].id)] == [10]
