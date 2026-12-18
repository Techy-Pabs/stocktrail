"""The database's own rules for customers, sales, sale lines and sold
movements, proven with raw SQL that skips every API check."""

import pytest
from sqlalchemy.exc import IntegrityError

from app.models import PaymentMethod
from app.models.sale import PAYMENT_METHOD_CHECK_SQL
from tests.test_stock_db import insert_batch, insert_receipt, insert_return_line, run, scalar


@pytest.fixture
def world(engine, make_pharmacy, make_user, make_product):
    """Pharmacies A and B, each with a user and a product; A's product has a
    batch, and A also has a second product and a customer."""
    a, b = make_pharmacy("Pharmacy A"), make_pharmacy("Pharmacy B")
    w = {
        "a": a.id,
        "b": b.id,
        "user_a": make_user(a).id,
        "user_b": make_user(b).id,
        "product_a": make_product(a, "A's paracetamol").id,
        "product_a2": make_product(a, "A's amoxicillin").id,
        "product_b": make_product(b, "B's paracetamol").id,
    }
    w["receipt_a"] = insert_receipt(engine, w["a"], w["user_a"])
    w["batch_a"] = insert_batch(engine, w["a"], w["product_a"], w["receipt_a"])
    w["customer_a"] = insert_customer(engine, w["a"])
    w["customer_b"] = insert_customer(engine, w["b"])
    w["sale_a"] = insert_sale(engine, w["a"], w["user_a"])
    w["line_a"] = insert_line(engine, w["a"], w["sale_a"], w["product_a"])
    return w


def insert_customer(engine, pharmacy_id, full_name="Chidinma Eze", email=None):
    return scalar(
        engine,
        "INSERT INTO customers (pharmacy_id, full_name, email) VALUES (:p, :name, :email) RETURNING id",
        p=pharmacy_id,
        name=full_name,
        email=email,
    )


def insert_sale(engine, pharmacy_id, user_id, customer_id=None, payment_method="cash", total=0):
    return scalar(
        engine,
        "INSERT INTO sales (pharmacy_id, sold_by, customer_id, payment_method, total_kobo) "
        "VALUES (:p, :u, :c, :m, :t) RETURNING id",
        p=pharmacy_id,
        u=user_id,
        c=customer_id,
        m=payment_method,
        t=total,
    )


def insert_line(engine, pharmacy_id, sale_id, product_id, line_number=1, quantity=2, price=50000, total=None):
    return scalar(
        engine,
        "INSERT INTO sale_lines (pharmacy_id, sale_id, line_number, product_id, quantity, unit_price_kobo, "
        "line_total_kobo) VALUES (:p, :sale, :n, :product, :q, :price, :total) RETURNING id",
        p=pharmacy_id,
        sale=sale_id,
        n=line_number,
        product=product_id,
        q=quantity,
        price=price,
        total=quantity * price if total is None else total,
    )


def insert_sold(engine, w, sale_line_id, product_id=None, movement_type="sold", quantity=-1, return_line_id=None):
    return scalar(
        engine,
        "INSERT INTO stock_movements (pharmacy_id, product_id, batch_id, created_by, movement_type, quantity, "
        "sale_line_id, return_line_id) VALUES (:p, :product, :batch, :user, :type, :quantity, :line, :return_line) "
        "RETURNING id",
        p=w["a"],
        product=product_id or w["product_a"],
        batch=w["batch_a"],
        user=w["user_a"],
        type=movement_type,
        quantity=quantity,
        line=sale_line_id,
        return_line=return_line_id,
    )


# --- Sold movements and their sale lines ----------------------------------------------------


def test_a_sold_movement_with_its_line_is_accepted(engine, world):
    assert insert_sold(engine, world, world["line_a"])


def test_a_sold_movement_without_a_sale_line_is_refused(engine, world):
    with pytest.raises(IntegrityError, match="ck_stock_movements_sale_line_only_for_sold"):
        insert_sold(engine, world, None)


@pytest.mark.parametrize("movement_type, quantity", [("received", 1), ("returned", 1), ("written_off", -1)])
def test_only_sold_movements_may_have_a_sale_line(engine, world, movement_type, quantity):
    # A returned movement gets its return line too, so only the sale line is wrong
    return_line = insert_return_line(engine, world["a"], world["user_a"], world["line_a"])
    with pytest.raises(IntegrityError, match="ck_stock_movements_sale_line_only_for_sold"):
        insert_sold(
            engine,
            world,
            world["line_a"],
            movement_type=movement_type,
            quantity=quantity,
            return_line_id=return_line if movement_type == "returned" else None,
        )


def test_a_sold_movement_cant_use_another_products_line(engine, world):
    # The line sells product_a2; the movement takes product_a's stock
    other_line = insert_line(engine, world["a"], world["sale_a"], world["product_a2"], line_number=2)

    with pytest.raises(IntegrityError, match="fk_stock_movements_sale_line_id_sale_lines"):
        insert_sold(engine, world, other_line)


def test_a_sold_movement_cant_use_another_pharmacys_line(engine, world):
    sale_b = insert_sale(engine, world["b"], world["user_b"])
    line_b = insert_line(engine, world["b"], sale_b, world["product_b"])

    with pytest.raises(IntegrityError, match="fk_stock_movements_sale_line_id_sale_lines"):
        insert_sold(engine, world, line_b)


# --- Sales and lines are immutable ------------------------------------------------------------------


@pytest.mark.parametrize(
    "sql",
    [
        "UPDATE sales SET total_kobo = 1 WHERE id = :sale",
        "UPDATE sales SET payment_method = 'pos' WHERE id = :sale",
        "DELETE FROM sales WHERE id = :sale",
        "UPDATE sale_lines SET unit_price_kobo = 1, line_total_kobo = 2 WHERE id = :line",
        "DELETE FROM sale_lines WHERE id = :line",
    ],
)
def test_sales_and_lines_cant_be_changed_or_deleted(engine, world, sql):
    table = sql.split()[2] if sql.startswith("DELETE") else sql.split()[1]
    operation = sql.split()[0]

    with pytest.raises(IntegrityError, match=f"{table} rows can't be changed or deleted \\({operation} refused\\)"):
        run(engine, sql, sale=world["sale_a"], line=world["line_a"])


def test_a_sale_with_no_lines_still_cant_be_deleted(engine, world):
    # No line points at it, so only the trigger can refuse this
    empty = insert_sale(engine, world["a"], world["user_a"])

    with pytest.raises(IntegrityError, match="sales rows can't be changed or deleted \\(DELETE refused\\)"):
        run(engine, "DELETE FROM sales WHERE id = :id", id=empty)


def test_truncate_still_cleans_up_for_the_tests(engine, world):
    insert_sold(engine, world, world["line_a"])

    run(engine, "TRUNCATE users, pharmacies CASCADE")

    for table in ("sales", "sale_lines", "customers", "stock_movements"):
        assert scalar(engine, f"SELECT count(*) FROM {table}") == 0


# --- Money -------------------------------------------------------------------------------------------


def test_line_totals_and_sale_totals_go_past_the_integer_limit(engine, world):
    # 100,000 units at the highest price a product can have: about 2.1 trillion naira
    total = 100_000 * 2_147_483_647
    sale = insert_sale(engine, world["a"], world["user_a"], total=total)
    line = insert_line(engine, world["a"], sale, world["product_a"], quantity=100_000, price=2_147_483_647)

    assert scalar(engine, "SELECT line_total_kobo FROM sale_lines WHERE id = :id", id=line) == total
    assert scalar(engine, "SELECT total_kobo FROM sales WHERE id = :id", id=sale) == total


@pytest.mark.parametrize(
    "values, constraint",
    [
        ({"total": 99_999}, "ck_sale_lines_line_total_matches"),
        ({"quantity": 0, "total": 0}, "ck_sale_lines_quantity_positive"),
        ({"price": -1, "total": -2}, "ck_sale_lines_unit_price_not_negative"),
        ({"line_number": 0}, "ck_sale_lines_line_number_positive"),
        ({"line_number": 1}, "uq_sale_lines_sale_id_line_number"),
    ],
)
def test_sale_line_checks(engine, world, values, constraint):
    with pytest.raises(IntegrityError, match=constraint):
        insert_line(engine, world["a"], world["sale_a"], world["product_a2"], **({"line_number": 2} | values))


def test_sale_checks(engine, world):
    with pytest.raises(IntegrityError, match="ck_sales_payment_method_valid"):
        insert_sale(engine, world["a"], world["user_a"], payment_method="cheque")
    with pytest.raises(IntegrityError, match="ck_sales_total_not_negative"):
        insert_sale(engine, world["a"], world["user_a"], total=-1)


def test_payment_method_sql_matches_the_enum():
    for method in PaymentMethod:
        assert f"'{method.value}'" in PAYMENT_METHOD_CHECK_SQL
    assert PAYMENT_METHOD_CHECK_SQL.count("'") == 2 * len(PaymentMethod)


# --- Same pharmacy keys ------------------------------------------------------------------------------


def test_a_sale_cant_name_another_pharmacys_customer_or_seller(engine, world):
    with pytest.raises(IntegrityError, match="fk_sales_customer_id_customers"):
        insert_sale(engine, world["a"], world["user_a"], customer_id=world["customer_b"])
    with pytest.raises(IntegrityError, match="fk_sales_sold_by_users"):
        insert_sale(engine, world["a"], world["user_b"])
    assert insert_sale(engine, world["a"], world["user_a"], customer_id=world["customer_a"])


def test_a_line_cant_mix_pharmacies(engine, world):
    with pytest.raises(IntegrityError, match="fk_sale_lines_product_id_products"):
        insert_line(engine, world["a"], world["sale_a"], world["product_b"], line_number=2)
    sale_b = insert_sale(engine, world["b"], world["user_b"])
    with pytest.raises(IntegrityError, match="fk_sale_lines_sale_id_sales"):
        insert_line(engine, world["a"], sale_b, world["product_a"])


@pytest.mark.parametrize(
    "table, constraint",
    [
        ("customers", "uq_customers_id_pharmacy_id"),
        ("sales", "uq_sales_id_pharmacy_id"),
        ("sale_lines", "uq_sale_lines_id_pharmacy_id"),
        ("sale_lines", "uq_sale_lines_id_product_id_pharmacy_id"),
    ],
)
def test_same_pharmacy_unique_keys_exist(engine, table, constraint):
    assert (
        scalar(
            engine,
            "SELECT count(*) FROM pg_constraint "
            "WHERE conname = :name AND contype = 'u' AND conrelid = CAST(:table AS regclass)",
            name=constraint,
            table=table,
        )
        == 1
    )


# --- Customers ----------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "full_name, email, constraint",
    [
        ("   ", None, "ck_customers_full_name_not_blank"),
        ("Emeka Nwosu", "Emeka@Example.com", "ck_customers_email_lowercase"),
    ],
)
def test_customer_checks(engine, world, full_name, email, constraint):
    with pytest.raises(IntegrityError, match=constraint):
        insert_customer(engine, world["a"], full_name, email)


def test_two_customers_can_share_a_name(engine, world):
    assert insert_customer(engine, world["a"], "Chidinma Eze") != world["customer_a"]


def test_customer_updated_at_is_set_on_update(engine, world):
    customer = world["customer_a"]
    # Inserted in an earlier transaction, so now() has moved on since
    assert scalar(engine, "SELECT updated_at = created_at FROM customers WHERE id = :id", id=customer)

    run(engine, "UPDATE customers SET phone = '0803 555 0100' WHERE id = :id", id=customer)

    assert scalar(engine, "SELECT updated_at > created_at FROM customers WHERE id = :id", id=customer)


def test_customers_have_only_contact_details(engine):
    # No notes or other free text: nothing medical can be stored about a customer
    columns = scalar(
        engine, "SELECT array_agg(column_name::text) FROM information_schema.columns WHERE table_name = 'customers'"
    )
    assert set(columns) == {"id", "pharmacy_id", "full_name", "phone", "email", "is_active", "created_at", "updated_at"}
