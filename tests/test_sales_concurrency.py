"""Two sales at the same moment. create_sale locks the products' rows (in id
order) before reading any stock, so sales of the same product run one after
the other: the second sees what the first took. These tests hold the lock in
a third session to line both sales up at the starting gate, then let them go
together."""

import threading

import pytest
from sqlalchemy import func, select

from app.core.errors import InsufficientStock
from app.models import Product, Role, Sale, StockMovement
from app.schemas.sales import CreateSaleRequest
from app.services import sales as service


@pytest.fixture
def setup(make_pharmacy, make_user, make_product, make_receipt):
    pharmacy = make_pharmacy()
    owner = make_user(pharmacy, role=Role.OWNER)
    sellers = [make_user(pharmacy, role=Role.STAFF) for _ in range(2)]
    products = [make_product(pharmacy, name) for name in ("Product A", "Product B")]
    return pharmacy, owner, sellers, products


def race(session_factory, locked_product_ids, sales):
    """Run each (user, lines) sale in its own thread and session at the same
    moment. Returns each one's outcome: "sold", "insufficient_stock" or the error."""
    gate = session_factory()
    outcomes = [None] * len(sales)
    sessions = [session_factory() for _ in sales]

    def run(index, user, lines):
        body = CreateSaleRequest(payment_method="cash", lines=[{"product_id": p.id, "quantity": q} for p, q in lines])
        try:
            service.create_sale(sessions[index], user, body)
            # create_sale leaves the commit to its caller (the route does it through run_once)
            sessions[index].commit()
            outcomes[index] = "sold"
        except InsufficientStock:
            outcomes[index] = "insufficient_stock"
        except Exception as error:  # a deadlock would land here
            outcomes[index] = repr(error)

    try:
        # Hold the products, so neither sale can get past its first step
        gate.execute(select(Product.id).where(Product.id.in_(locked_product_ids)).with_for_update())
        threads = [threading.Thread(target=run, args=(i, *sale)) for i, sale in enumerate(sales)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=1)
            assert thread.is_alive(), "each sale should be waiting at the lock"
        # Open the gate: both go at once
        gate.rollback()
        for thread in threads:
            thread.join(timeout=20)
            assert not thread.is_alive()
    finally:
        gate.close()
        for session in sessions:
            session.close()
    return outcomes


def stock_of(db, product):
    db.expire_all()
    return db.scalar(select(func.sum(StockMovement.quantity)).where(StockMovement.product_id == product.id))


def test_two_sales_of_the_last_units_one_wins(session_factory, db, setup, make_receipt):
    pharmacy, owner, (first, second), (product, _) = setup
    make_receipt(owner, [{"product": product, "quantity": 5}])

    outcomes = race(session_factory, [product.id], [(first, [(product, 5)]), (second, [(product, 5)])])

    assert sorted(outcomes) == ["insufficient_stock", "sold"]
    assert stock_of(db, product) == 0
    assert db.scalar(select(func.count()).select_from(Sale)) == 1


def test_many_small_sales_never_oversell(session_factory, db, setup, make_receipt):
    pharmacy, owner, sellers, (product, _) = setup
    make_receipt(owner, [{"product": product, "quantity": 7}])

    # Eight sales of 1 race for 7 units
    outcomes = race(session_factory, [product.id], [(sellers[n % 2], [(product, 1)]) for n in range(8)])

    assert sorted(outcomes) == ["insufficient_stock"] + ["sold"] * 7
    assert stock_of(db, product) == 0


def test_opposite_product_orders_dont_deadlock(session_factory, db, setup, make_receipt):
    pharmacy, owner, (first, second), (a, b) = setup
    make_receipt(owner, [{"product": a, "quantity": 10}, {"product": b, "quantity": 10}])

    # One sale lists A then B, the other B then A
    outcomes = race(session_factory, [a.id, b.id], [(first, [(a, 2), (b, 2)]), (second, [(b, 3), (a, 3)])])

    assert outcomes == ["sold", "sold"]
    assert (stock_of(db, a), stock_of(db, b)) == (5, 5)
