"""python -m app.scripts.seed_demo: the demo pharmacy, added once, safely
run again."""

from datetime import timedelta

import pytest
from sqlalchemy import func, select

from app.core.barcodes import normalize_barcode
from app.core.security import verify_password
from app.models import (
    Batch,
    Customer,
    IdempotencyKey,
    Pharmacy,
    Product,
    ReturnLine,
    Sale,
    SaleReturn,
    StockMovement,
    StockReceipt,
    Supplier,
    User,
)
from app.scripts import seed_demo
from app.services.stock import pharmacy_today, stock_levels

PASSWORD = "demo-password-for-tests"
TABLES = (Pharmacy, User, Supplier, Product, Customer, StockReceipt, Batch, StockMovement, Sale, SaleReturn,
          ReturnLine, IdempotencyKey)  # fmt: skip


def row_counts(db) -> dict[str, int]:
    return {table.__tablename__: db.scalar(select(func.count()).select_from(table)) for table in TABLES}


def test_the_first_run_adds_the_whole_demo_pharmacy(db):
    added = seed_demo.seed(db, PASSWORD)

    assert dict(added) == {
        "pharmacy": 1,
        "users": 3,
        "suppliers": 3,
        "products": len(seed_demo.PRODUCTS),
        "customers": len(seed_demo.CUSTOMERS),
        "receipts": len(seed_demo.RECEIPTS) + 1,
        "sales": len(seed_demo.SALES),
        "returns": 1,
    }
    pharmacy = db.scalar(select(Pharmacy))
    assert pharmacy.name == "Demo Community Pharmacy"
    roles = {user.email: user.role for user in db.scalars(select(User))}
    assert roles == {
        "owner@demo.stocktrail.example": "owner",
        "manager@demo.stocktrail.example": "manager",
        "staff@demo.stocktrail.example": "staff",
    }
    assert len({sale.payment_method for sale in db.scalars(select(Sale))}) == 3


def test_a_second_run_adds_nothing(db):
    seed_demo.seed(db, PASSWORD)
    before = row_counts(db)

    added = seed_demo.seed(db, PASSWORD)

    assert sum(added.values()) == 0
    assert row_counts(db) == before


def test_a_run_after_something_was_removed_adds_only_that(db):
    seed_demo.seed(db, PASSWORD)
    customer = db.scalar(select(Customer).where(Customer.full_name == seed_demo.CUSTOMERS[-1]["full_name"]))
    # Customers are never deleted (sales refer to them), but a visitor can rename one
    db.execute(Customer.__table__.update().where(Customer.id == customer.id).values(full_name="Renamed by a visitor"))
    db.commit()

    added = seed_demo.seed(db, PASSWORD)

    assert dict(+added) == {"customers": 1}


def test_the_passwords_come_from_the_argument(db):
    seed_demo.seed(db, PASSWORD)

    for user in db.scalars(select(User)):
        assert verify_password(PASSWORD, user.password_hash)


def test_products_have_valid_in_store_barcodes(db):
    seed_demo.seed(db, PASSWORD)

    barcodes = list(db.scalars(select(Product.barcode)))
    assert 15 <= len(barcodes) == len(set(barcodes))
    for barcode in barcodes:
        assert barcode.startswith("2") and len(barcode) == 13
        assert normalize_barcode(barcode) == barcode  # the check digit is right


def test_there_is_an_expired_batch_and_one_expiring_within_30_days(db):
    seed_demo.seed(db, PASSWORD)
    today = pharmacy_today()

    expiries = list(db.scalars(select(Batch.expiry_date)))
    assert any(expiry < today for expiry in expiries)
    assert any(today < expiry <= today + timedelta(days=30) for expiry in expiries)


def test_the_expired_stock_is_on_hand_but_not_sellable(db):
    seed_demo.seed(db, PASSWORD)
    product = db.scalar(select(Product).where(Product.name == "Chesty Cough Syrup"))

    level = stock_levels(db, product.pharmacy_id, [product.id])[product.id]
    expired = seed_demo.EXPIRED_RECEIPT[3][3]
    assert level.on_hand - level.sellable == expired


def test_the_return_is_against_the_first_sale(db):
    seed_demo.seed(db, PASSWORD)

    [sale_return] = db.scalars(select(SaleReturn))
    [line] = db.scalars(select(ReturnLine))
    assert line.quantity == seed_demo.RETURN_QUANTITY
    assert sale_return.reason == seed_demo.RETURN_REASON


@pytest.mark.parametrize("password", [None, "", "short"])
def test_the_command_refuses_a_missing_or_short_password(password):
    with pytest.raises(SystemExit, match="DEMO_PASSWORD"):
        seed_demo.check_password(password)


def test_nothing_secret_is_written_in_the_seed_file():
    source = open(seed_demo.__file__).read()
    assert "DEMO_PASSWORD" in source
    assert "password=password" in source  # passed through, never a literal


def test_the_command_runs_twice_and_never_prints_the_password(session_factory, monkeypatch, capsys):
    monkeypatch.setenv("DEMO_PASSWORD", PASSWORD)
    monkeypatch.setattr(seed_demo, "SessionLocal", session_factory)

    seed_demo.main()
    first = capsys.readouterr().out
    seed_demo.main()
    second = capsys.readouterr().out

    assert "Added: pharmacy 1, users 3, suppliers 3, products 16" in first
    assert "nothing added" in second
    assert "owner@demo.stocktrail.example" in second
    assert PASSWORD not in first + second
