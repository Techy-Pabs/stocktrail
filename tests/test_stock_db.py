"""The stock tables' own rules, proven with raw SQL that skips every API check:
composite foreign keys that keep references inside one pharmacy, the
append-only triggers, and the CHECKs on the ledger."""

import uuid

import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from app.models import MovementType
from app.models.stock import MOVEMENT_SIGN_CHECK_SQL, MOVEMENT_TYPE_CHECK_SQL


def scalar(engine, sql, **params):
    with engine.begin() as conn:
        return conn.scalar(text(sql), params)


def run(engine, sql, **params):
    with engine.begin() as conn:
        conn.execute(text(sql), params)


@pytest.fixture
def world(engine, make_pharmacy, make_user, make_product, make_supplier):
    """Two pharmacies, A and B, each with a user, a product and a supplier,
    and in A a receipt with one batch of its product."""
    pharmacy_a, pharmacy_b = make_pharmacy("Pharmacy A"), make_pharmacy("Pharmacy B")
    w = {
        "a": pharmacy_a.id,
        "b": pharmacy_b.id,
        "user_a": make_user(pharmacy_a).id,
        "user_b": make_user(pharmacy_b).id,
        "product_a": make_product(pharmacy_a, "A's paracetamol").id,
        "product_a2": make_product(pharmacy_a, "A's amoxicillin").id,
        "product_b": make_product(pharmacy_b, "B's paracetamol").id,
        "supplier_a": make_supplier(pharmacy_a, "A's supplier").id,
        "supplier_b": make_supplier(pharmacy_b, "B's supplier").id,
    }
    w["receipt_a"] = insert_receipt(engine, w["a"], w["user_a"], w["supplier_a"])
    w["receipt_b"] = insert_receipt(engine, w["b"], w["user_b"], w["supplier_b"])
    w["batch_a"] = insert_batch(engine, w["a"], w["product_a"], w["receipt_a"])
    # A sold movement needs a sale line for its product, and a returned one a
    # return line: one of each for product_a
    w["line_a"] = insert_sale_line(engine, w["a"], w["user_a"], w["product_a"])
    w["return_line_a"] = insert_return_line(engine, w["a"], w["user_a"], w["line_a"])
    return w


def links(w, movement_type):
    """The line a movement of this type must point at, in product_a's world."""
    return {
        "sale_line_id": w["line_a"] if movement_type == "sold" else None,
        "return_line_id": w["return_line_a"] if movement_type == "returned" else None,
    }


def insert_return_line(engine, pharmacy_id, user_id, sale_line_id, quantity=1):
    """A one-line return of the sale line (refund 0); returns the return line's id."""
    sale_id, product_id = (
        scalar(engine, f"SELECT {column} FROM sale_lines WHERE id = :line", line=sale_line_id)
        for column in ("sale_id", "product_id")
    )
    return_id = scalar(
        engine,
        "INSERT INTO sale_returns (pharmacy_id, sale_id, processed_by, reason, refund_total_kobo) "
        "VALUES (:p, :sale, :u, 'Test return', 0) RETURNING id",
        p=pharmacy_id,
        sale=sale_id,
        u=user_id,
    )
    return scalar(
        engine,
        "INSERT INTO return_lines (pharmacy_id, return_id, sale_id, line_number, sale_line_id, product_id, "
        "quantity, refund_kobo) VALUES (:p, :ret, :sale, 1, :line, :product, :q, 0) RETURNING id",
        p=pharmacy_id,
        ret=return_id,
        sale=sale_id,
        line=sale_line_id,
        product=product_id,
        q=quantity,
    )


def insert_sale_line(engine, pharmacy_id, user_id, product_id):
    """A one-line sale of the product (price 0); returns the line's id."""
    sale_id = scalar(
        engine,
        "INSERT INTO sales (pharmacy_id, sold_by, payment_method, total_kobo) VALUES (:p, :u, 'cash', 0) RETURNING id",
        p=pharmacy_id,
        u=user_id,
    )
    return scalar(
        engine,
        "INSERT INTO sale_lines (pharmacy_id, sale_id, line_number, product_id, quantity, unit_price_kobo, "
        "line_total_kobo) VALUES (:p, :sale, 1, :product, 1, 0, 0) RETURNING id",
        p=pharmacy_id,
        sale=sale_id,
        product=product_id,
    )


def insert_receipt(engine, pharmacy_id, user_id, supplier_id=None):
    return scalar(
        engine,
        "INSERT INTO stock_receipts (pharmacy_id, received_by, supplier_id) VALUES (:p, :u, :s) RETURNING id",
        p=pharmacy_id,
        u=user_id,
        s=supplier_id,
    )


def insert_batch(engine, pharmacy_id, product_id, receipt_id, line_number=1, **overrides):
    values = {"batch_number": "PA2611", "unit_cost_kobo": 35000} | overrides
    return scalar(
        engine,
        "INSERT INTO batches (pharmacy_id, product_id, receipt_id, line_number, batch_number, unit_cost_kobo) "
        "VALUES (:p, :product, :receipt, :line, :batch_number, :unit_cost_kobo) RETURNING id",
        p=pharmacy_id,
        product=product_id,
        receipt=receipt_id,
        line=line_number,
        **values,
    )


def insert_movement(engine, pharmacy_id, product_id, batch_id, user_id, movement_type="received", quantity=10, **extra):
    return scalar(
        engine,
        "INSERT INTO stock_movements (pharmacy_id, product_id, batch_id, created_by, movement_type, quantity, "
        "receipt_id, reason, sale_line_id, return_line_id) "
        "VALUES (:p, :product, :batch, :user, :type, :quantity, :receipt, :reason, :line, :return_line) RETURNING id",
        p=pharmacy_id,
        product=product_id,
        batch=batch_id,
        user=user_id,
        type=movement_type,
        quantity=quantity,
        receipt=extra.get("receipt_id"),
        reason=extra.get("reason"),
        line=extra.get("sale_line_id"),
        return_line=extra.get("return_line_id"),
    )


# --- The rows that should work do -------------------------------------------------


def test_same_pharmacy_rows_are_accepted(engine, world):
    w = world
    insert_movement(engine, w["a"], w["product_a"], w["batch_a"], w["user_a"], receipt_id=w["receipt_a"])


# --- Composite keys: nothing points across pharmacies -------------------------------


def test_batch_cant_point_at_another_pharmacys_product(engine, world):
    w = world
    # A batch in pharmacy B, on B's receipt, for pharmacy A's product
    with pytest.raises(IntegrityError, match="fk_batches_product_id_products"):
        insert_batch(engine, w["b"], w["product_a"], w["receipt_b"])


def test_batch_cant_point_at_another_pharmacys_receipt(engine, world):
    w = world
    with pytest.raises(IntegrityError, match="fk_batches_receipt_id_stock_receipts"):
        insert_batch(engine, w["a"], w["product_a"], w["receipt_b"], line_number=2)


def test_movement_cant_point_at_another_pharmacys_product(engine, world):
    w = world
    # A movement in pharmacy B for pharmacy A's product and batch
    with pytest.raises(IntegrityError, match="fk_stock_movements_batch_id_batches"):
        insert_movement(engine, w["b"], w["product_a"], w["batch_a"], w["user_b"])


def test_movement_cant_use_a_batch_of_a_different_product(engine, world):
    w = world
    # Same pharmacy, but batch_a belongs to product_a, not product_a2
    with pytest.raises(IntegrityError, match="fk_stock_movements_batch_id_batches"):
        insert_movement(engine, w["a"], w["product_a2"], w["batch_a"], w["user_a"])


def test_movement_cant_point_at_another_pharmacys_receipt(engine, world):
    w = world
    with pytest.raises(IntegrityError, match="fk_stock_movements_receipt_id_stock_receipts"):
        insert_movement(engine, w["a"], w["product_a"], w["batch_a"], w["user_a"], receipt_id=w["receipt_b"])


def test_movement_cant_be_recorded_by_another_pharmacys_user(engine, world):
    w = world
    with pytest.raises(IntegrityError, match="fk_stock_movements_created_by_users"):
        insert_movement(engine, w["a"], w["product_a"], w["batch_a"], w["user_b"])


def test_receipt_cant_be_received_by_another_pharmacys_user(engine, world):
    w = world
    with pytest.raises(IntegrityError, match="fk_stock_receipts_received_by_users"):
        insert_receipt(engine, w["a"], w["user_b"])


def test_receipt_cant_name_another_pharmacys_supplier(engine, world):
    w = world
    with pytest.raises(IntegrityError, match="fk_stock_receipts_supplier_id_suppliers"):
        insert_receipt(engine, w["a"], w["user_a"], w["supplier_b"])


def test_receipt_without_a_supplier_is_fine(engine, world):
    # A NULL in a composite key means it isn't checked: no supplier, nothing to check
    assert insert_receipt(engine, world["a"], world["user_a"], None)


def test_nonexistent_references_are_refused(engine, world):
    w = world
    missing = uuid.uuid4()
    with pytest.raises(IntegrityError, match="fk_stock_receipts_received_by_users"):
        insert_receipt(engine, w["a"], missing)
    with pytest.raises(IntegrityError, match="fk_batches_product_id_products"):
        insert_batch(engine, w["a"], missing, w["receipt_a"], line_number=3)
    with pytest.raises(IntegrityError, match="fk_stock_movements_batch_id_batches"):
        insert_movement(engine, w["a"], w["product_a"], missing, w["user_a"])


# --- Append only ----------------------------------------------------------------


def test_movements_cant_be_updated(engine, world):
    w = world
    movement = insert_movement(engine, w["a"], w["product_a"], w["batch_a"], w["user_a"])

    with pytest.raises(IntegrityError, match="stock_movements rows can't be changed or deleted \\(UPDATE refused\\)"):
        run(engine, "UPDATE stock_movements SET quantity = 999 WHERE id = :id", id=movement)
    assert scalar(engine, "SELECT quantity FROM stock_movements WHERE id = :id", id=movement) == 10


def test_movements_cant_be_deleted(engine, world):
    w = world
    movement = insert_movement(engine, w["a"], w["product_a"], w["batch_a"], w["user_a"])

    with pytest.raises(IntegrityError, match="stock_movements rows can't be changed or deleted \\(DELETE refused\\)"):
        run(engine, "DELETE FROM stock_movements WHERE id = :id", id=movement)
    assert scalar(engine, "SELECT count(*) FROM stock_movements") == 1


def test_batches_cant_be_updated_or_deleted(engine, world):
    batch = world["batch_a"]

    with pytest.raises(IntegrityError, match="batches rows can't be changed or deleted \\(UPDATE refused\\)"):
        run(engine, "UPDATE batches SET unit_cost_kobo = 1, expiry_date = '2000-01-01' WHERE id = :id", id=batch)
    with pytest.raises(IntegrityError, match="batches rows can't be changed or deleted \\(DELETE refused\\)"):
        run(engine, "DELETE FROM batches WHERE id = :id", id=batch)
    assert scalar(engine, "SELECT unit_cost_kobo FROM batches WHERE id = :id", id=batch) == 35000


def test_receipts_cant_be_updated(engine, world):
    receipt = world["receipt_a"]

    with pytest.raises(IntegrityError, match="stock_receipts rows can't be changed or deleted \\(UPDATE refused\\)"):
        run(engine, "UPDATE stock_receipts SET notes = 'rewritten' WHERE id = :id", id=receipt)
    assert scalar(engine, "SELECT notes FROM stock_receipts WHERE id = :id", id=receipt) is None


def test_receipts_cant_be_deleted(engine, world):
    # A receipt with no batches or movements, so no foreign key is in the way:
    # only the trigger can refuse this
    receipt = world["receipt_b"]

    with pytest.raises(IntegrityError, match="stock_receipts rows can't be changed or deleted \\(DELETE refused\\)"):
        run(engine, "DELETE FROM stock_receipts WHERE id = :id", id=receipt)
    assert scalar(engine, "SELECT count(*) FROM stock_receipts WHERE id = :id", id=receipt) == 1


def test_an_update_matching_no_rows_does_nothing(engine, world):
    # Row triggers only fire for rows actually touched
    run(engine, "UPDATE stock_movements SET quantity = 1 WHERE false")


def test_truncate_still_empties_the_tables_for_test_cleanup(engine, world):
    """The triggers are row triggers, which TRUNCATE doesn't fire, so the test
    suite's cleanup (TRUNCATE ... CASCADE before each test) keeps working."""
    w = world
    insert_movement(engine, w["a"], w["product_a"], w["batch_a"], w["user_a"])

    # The same statement as the session_factory fixture in conftest.py
    run(engine, "TRUNCATE users, pharmacies CASCADE")

    assert scalar(engine, "SELECT count(*) FROM stock_movements") == 0
    assert scalar(engine, "SELECT count(*) FROM batches") == 0
    assert scalar(engine, "SELECT count(*) FROM stock_receipts") == 0


# --- The ledger's CHECKs ----------------------------------------------------------


@pytest.mark.parametrize(
    "movement_type, quantity",
    [("received", 5), ("returned", 1), ("sold", -2), ("written_off", -3), ("adjusted", 4), ("adjusted", -4)],
)
def test_right_signs_are_accepted(engine, world, movement_type, quantity):
    w = world
    insert_movement(
        engine, w["a"], w["product_a"], w["batch_a"], w["user_a"], movement_type, quantity, **links(w, movement_type)
    )


@pytest.mark.parametrize(
    "movement_type, quantity",
    [("received", -5), ("returned", -1), ("sold", 2), ("written_off", 3)],
)
def test_wrong_signs_are_refused(engine, world, movement_type, quantity):
    w = world
    with pytest.raises(IntegrityError, match="ck_stock_movements_quantity_sign_matches_type"):
        insert_movement(
            engine,
            w["a"],
            w["product_a"],
            w["batch_a"],
            w["user_a"],
            movement_type,
            quantity,
            **links(w, movement_type),
        )


@pytest.mark.parametrize("movement_type", ["received", "returned", "sold", "written_off", "adjusted"])
def test_zero_is_refused_for_every_type(engine, world, movement_type):
    w = world
    with pytest.raises(IntegrityError, match="ck_stock_movements_quantity"):
        insert_movement(
            engine, w["a"], w["product_a"], w["batch_a"], w["user_a"], movement_type, 0, **links(w, movement_type)
        )


def test_unknown_movement_type_is_refused(engine, world):
    w = world
    with pytest.raises(IntegrityError, match="ck_stock_movements_movement_type_valid"):
        insert_movement(engine, w["a"], w["product_a"], w["batch_a"], w["user_a"], "stolen", -1)


def test_blank_reason_is_refused(engine, world):
    w = world
    with pytest.raises(IntegrityError, match="ck_stock_movements_reason_not_blank"):
        insert_movement(engine, w["a"], w["product_a"], w["batch_a"], w["user_a"], reason="   ")


def test_movement_type_sql_matches_the_enum():
    for movement_type in MovementType:
        assert f"'{movement_type.value}'" in MOVEMENT_TYPE_CHECK_SQL
        assert f"'{movement_type.value}'" in MOVEMENT_SIGN_CHECK_SQL
    assert MOVEMENT_TYPE_CHECK_SQL.count("'") == 2 * len(MovementType)


# --- Batch and receipt CHECKs -----------------------------------------------------


@pytest.mark.parametrize(
    "overrides, constraint",
    [
        ({"batch_number": "   "}, "ck_batches_batch_number_not_blank"),
        ({"unit_cost_kobo": -1}, "ck_batches_unit_cost_not_negative"),
    ],
)
def test_batch_checks(engine, world, overrides, constraint):
    w = world
    with pytest.raises(IntegrityError, match=constraint):
        insert_batch(engine, w["a"], w["product_a"], w["receipt_a"], line_number=5, **overrides)


def test_line_numbers_are_positive_and_unique_per_receipt(engine, world):
    w = world
    with pytest.raises(IntegrityError, match="ck_batches_line_number_positive"):
        insert_batch(engine, w["a"], w["product_a"], w["receipt_a"], line_number=0)
    with pytest.raises(IntegrityError, match="uq_batches_receipt_id_line_number"):
        insert_batch(engine, w["a"], w["product_a2"], w["receipt_a"], line_number=1)


@pytest.mark.parametrize("column", ["reference", "notes"])
def test_receipt_text_cant_be_blank(engine, world, column):
    w = world
    with pytest.raises(IntegrityError, match=f"ck_stock_receipts_{column}_not_blank"):
        run(
            engine,
            f"INSERT INTO stock_receipts (pharmacy_id, received_by, {column}) VALUES (:p, :u, '  ')",
            p=w["a"],
            u=w["user_a"],
        )


@pytest.mark.parametrize(
    "table, constraint",
    [
        ("users", "uq_users_id_pharmacy_id"),
        ("stock_receipts", "uq_stock_receipts_id_pharmacy_id"),
        ("batches", "uq_batches_id_pharmacy_id"),
        ("batches", "uq_batches_id_product_id_pharmacy_id"),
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


def test_the_ledger_is_indexed_by_pharmacy_and_date(engine):
    """The ledger lists newest first and filters by date: this index serves both."""
    definition = scalar(
        engine,
        "SELECT indexdef FROM pg_indexes WHERE tablename = 'stock_movements' AND indexname = :name",
        name="ix_stock_movements_pharmacy_id_created_at",
    )
    assert definition is not None
    assert definition.endswith("(pharmacy_id, created_at)")
