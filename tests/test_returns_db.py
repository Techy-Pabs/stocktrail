"""The database's own rules for returns, return lines, returned movements and
idempotency keys, proven with raw SQL that skips every API check."""

import json

import pytest
from sqlalchemy.exc import IntegrityError

from app.models.stock import RETURN_LINE_CHECK_SQL
from tests.test_sales_db import insert_line, insert_sale, world  # noqa: F401 (world is a fixture)
from tests.test_stock_db import run, scalar

HASH = "a" * 64


@pytest.fixture
def returns(engine, world):  # noqa: F811
    """world, plus a return of A's sale line with one line, and a sale line of
    A's second product."""
    w = world
    w["return_a"] = insert_return(engine, w["a"], w["sale_a"], w["user_a"])
    w["return_line_a"] = insert_return_line(engine, w["a"], w["return_a"], w["line_a"], w["product_a"])
    w["line_a2"] = insert_line(engine, w["a"], w["sale_a"], w["product_a2"], line_number=2)
    return w


def insert_return(engine, pharmacy_id, sale_id, user_id, reason="Unopened", refund=0):
    return scalar(
        engine,
        "INSERT INTO sale_returns (pharmacy_id, sale_id, processed_by, reason, refund_total_kobo) "
        "VALUES (:p, :sale, :u, :reason, :refund) RETURNING id",
        p=pharmacy_id,
        sale=sale_id,
        u=user_id,
        reason=reason,
        refund=refund,
    )


def insert_return_line(
    engine, pharmacy_id, return_id, sale_line_id, product_id, line_number=1, quantity=1, refund=0, sale_id=None
):
    """sale_id defaults to the return's sale, as the API always sets it."""
    return scalar(
        engine,
        "INSERT INTO return_lines (pharmacy_id, return_id, sale_id, line_number, sale_line_id, product_id, quantity, "
        "refund_kobo) VALUES (:p, :ret, COALESCE(:sale, (SELECT sale_id FROM sale_returns WHERE id = :ret)), "
        ":n, :line, :product, :q, :refund) RETURNING id",
        p=pharmacy_id,
        ret=return_id,
        sale=sale_id,
        n=line_number,
        line=sale_line_id,
        product=product_id,
        q=quantity,
        refund=refund,
    )


def insert_returned(engine, w, return_line_id, product_id=None, movement_type="returned", quantity=1, **lines):
    return scalar(
        engine,
        "INSERT INTO stock_movements (pharmacy_id, product_id, batch_id, created_by, movement_type, quantity, "
        "sale_line_id, return_line_id) VALUES (:p, :product, :batch, :user, :type, :quantity, :sale_line, "
        ":return_line) RETURNING id",
        p=w["a"],
        product=product_id or w["product_a"],
        batch=w["batch_a"],
        user=w["user_a"],
        type=movement_type,
        quantity=quantity,
        sale_line=lines.get("sale_line_id"),
        return_line=return_line_id,
    )


# --- Returned movements and their return lines ---------------------------------------------------


def test_a_returned_movement_with_its_line_is_accepted(engine, returns):
    assert insert_returned(engine, returns, returns["return_line_a"])


def test_a_returned_movement_without_a_return_line_is_refused(engine, returns):
    with pytest.raises(IntegrityError, match="ck_stock_movements_return_line_only_for_returned"):
        insert_returned(engine, returns, None)


@pytest.mark.parametrize("movement_type, quantity", [("received", 1), ("sold", -1), ("written_off", -1)])
def test_only_returned_movements_may_have_a_return_line(engine, returns, movement_type, quantity):
    # A sold movement gets its sale line too, so only the return line is wrong
    sale_line = returns["line_a"] if movement_type == "sold" else None
    with pytest.raises(IntegrityError, match="ck_stock_movements_return_line_only_for_returned"):
        insert_returned(
            engine, returns, returns["return_line_a"], movement_type=movement_type, quantity=quantity,
            sale_line_id=sale_line,
        )  # fmt: skip


def test_a_returned_movement_cant_use_another_products_return_line(engine, returns):
    # The return line brings back product_a2; the movement puts back product_a's stock
    other = insert_return_line(
        engine, returns["a"], returns["return_a"], returns["line_a2"], returns["product_a2"], line_number=2
    )

    with pytest.raises(IntegrityError, match="fk_stock_movements_return_line_id_return_lines"):
        insert_returned(engine, returns, other)


def test_a_returned_movement_cant_use_another_pharmacys_return_line(engine, returns):
    w = returns
    sale_b = insert_sale(engine, w["b"], w["user_b"])
    line_b = insert_line(engine, w["b"], sale_b, w["product_b"])
    return_b = insert_return(engine, w["b"], sale_b, w["user_b"])
    return_line_b = insert_return_line(engine, w["b"], return_b, line_b, w["product_b"])

    with pytest.raises(IntegrityError, match="fk_stock_movements_return_line_id_return_lines"):
        insert_returned(engine, w, return_line_b)


def test_return_line_sql_matches_the_migration():
    assert RETURN_LINE_CHECK_SQL == "(movement_type = 'returned') = (return_line_id IS NOT NULL)"


# --- Return lines ----------------------------------------------------------------------------------


def test_a_return_line_can_only_bring_back_its_sale_lines_product(engine, returns):
    w = returns
    # line_a sold product_a, not product_a2
    with pytest.raises(IntegrityError, match="fk_return_lines_sale_line_id_sale_lines"):
        insert_return_line(engine, w["a"], w["return_a"], w["line_a"], w["product_a2"], line_number=2)


def test_returns_and_lines_cant_mix_pharmacies(engine, returns):
    w = returns
    sale_b = insert_sale(engine, w["b"], w["user_b"])
    line_b = insert_line(engine, w["b"], sale_b, w["product_b"])

    # A's return of B's sale, or processed by B's user
    with pytest.raises(IntegrityError, match="fk_sale_returns_sale_id_sales"):
        insert_return(engine, w["a"], sale_b, w["user_a"])
    with pytest.raises(IntegrityError, match="fk_sale_returns_processed_by_users"):
        insert_return(engine, w["a"], w["sale_a"], w["user_b"])
    # A line on A's return bringing back B's sale line
    with pytest.raises(IntegrityError, match="fk_return_lines_sale_line_id_sale_lines"):
        insert_return_line(engine, w["a"], w["return_a"], line_b, w["product_b"], line_number=2)


@pytest.mark.parametrize(
    "values, constraint",
    [
        ({"quantity": 0}, "ck_return_lines_quantity_positive"),
        ({"refund": -1}, "ck_return_lines_refund_not_negative"),
        ({"line_number": 0}, "ck_return_lines_line_number_positive"),
        ({"line_number": 1}, "uq_return_lines_return_id_line_number"),
    ],
)
def test_return_line_checks(engine, returns, values, constraint):
    w = returns
    fields = {"line_number": 2} | values
    with pytest.raises(IntegrityError, match=constraint):
        insert_return_line(engine, w["a"], w["return_a"], w["line_a2"], w["product_a2"], **fields)


@pytest.mark.parametrize(
    "values, constraint",
    [
        ({"reason": "   "}, "ck_sale_returns_reason_not_blank"),
        ({"refund": -1}, "ck_sale_returns_refund_total_not_negative"),
    ],
)
def test_return_checks(engine, returns, values, constraint):
    w = returns
    with pytest.raises(IntegrityError, match=constraint):
        insert_return(engine, w["a"], w["sale_a"], w["user_a"], **values)


def test_refunds_go_past_the_integer_limit(engine, returns):
    w = returns
    big = 100_000 * 2_000_000_000
    return_id = insert_return(engine, w["a"], w["sale_a"], w["user_a"], refund=big)
    insert_return_line(engine, w["a"], return_id, w["line_a2"], w["product_a2"], refund=big)

    assert scalar(engine, "SELECT refund_total_kobo FROM sale_returns WHERE id = :id", id=return_id) == big


# --- A return line belongs to the sale being returned -------------------------------------------


def test_a_return_line_cant_bring_back_a_line_of_another_sale(engine, returns):
    """Same pharmacy, same product, a real sale line: only its sale is wrong.
    The return line's sale_id is the return's sale (its first key checks
    that), so the key to (sale_line_id, sale_id) finds no such sale line."""
    w = returns
    other_sale = insert_sale(engine, w["a"], w["user_a"])
    other_line = insert_line(engine, w["a"], other_sale, w["product_a"])

    with pytest.raises(IntegrityError, match="fk_return_lines_sale_line_id_sale_id_sale_lines"):
        insert_return_line(engine, w["a"], w["return_a"], other_line, w["product_a"], line_number=2)


def test_a_return_lines_sale_must_be_its_returns_sale(engine, returns):
    # Naming the other sale to match the sale line instead: now the return disagrees
    w = returns
    other_sale = insert_sale(engine, w["a"], w["user_a"])
    other_line = insert_line(engine, w["a"], other_sale, w["product_a"])

    with pytest.raises(IntegrityError, match="fk_return_lines_return_id_sale_id_sale_returns"):
        insert_return_line(engine, w["a"], w["return_a"], other_line, w["product_a"], line_number=2, sale_id=other_sale)


def test_a_line_of_the_returned_sale_is_accepted(engine, returns):
    w = returns
    assert insert_return_line(engine, w["a"], w["return_a"], w["line_a2"], w["product_a2"], line_number=2)


# --- Returns are immutable --------------------------------------------------------------------------


@pytest.mark.parametrize(
    "sql",
    [
        "UPDATE sale_returns SET refund_total_kobo = 1 WHERE id = :ret",
        "UPDATE sale_returns SET reason = 'Changed' WHERE id = :ret",
        "DELETE FROM sale_returns WHERE id = :ret",
        "UPDATE return_lines SET quantity = 2 WHERE id = :line",
        "DELETE FROM return_lines WHERE id = :line",
    ],
)
def test_returns_and_lines_cant_be_changed_or_deleted(engine, returns, sql):
    table = sql.split()[2] if sql.startswith("DELETE") else sql.split()[1]
    operation = sql.split()[0]

    with pytest.raises(IntegrityError, match=f"{table} rows can't be changed or deleted \\({operation} refused\\)"):
        run(engine, sql, ret=returns["return_a"], line=returns["return_line_a"])


def test_truncate_still_cleans_up_returns(engine, returns):
    insert_returned(engine, returns, returns["return_line_a"])

    run(engine, "TRUNCATE users, pharmacies CASCADE")

    for table in ("sale_returns", "return_lines", "stock_movements", "idempotency_keys"):
        assert scalar(engine, f"SELECT count(*) FROM {table}") == 0


# --- Idempotency keys ---------------------------------------------------------------------------------


def insert_key(engine, pharmacy_id, user_id, key="k1", status=None, body=None, request_hash=HASH):
    return scalar(
        engine,
        "INSERT INTO idempotency_keys (pharmacy_id, user_id, key, endpoint, request_hash, response_status, "
        "response_body) VALUES (:p, :u, :key, 'POST /api/v1/sales', :hash, :status, CAST(:body AS json)) "
        "RETURNING id",
        p=pharmacy_id,
        u=user_id,
        key=key,
        hash=request_hash,
        status=status,
        body=body if body is None or isinstance(body, str) else json.dumps(body),
    )


def test_a_key_can_be_filled_in_once_inserted(engine, world):  # noqa: F811
    # Not immutable: inserted first, then its response stored before the commit
    key = insert_key(engine, world["a"], world["user_a"])
    run(
        engine,
        "UPDATE idempotency_keys SET response_status = 201, response_body = '{\"id\": 1}' WHERE id = :id",
        id=key,
    )
    assert scalar(engine, "SELECT response_body FROM idempotency_keys WHERE id = :id", id=key) == {"id": 1}


def test_a_stored_response_keeps_its_exact_text(engine, world):  # noqa: F811
    # JSON (not JSONB) keeps key order and spacing exactly as sent
    text = '{"zeta": 1,  "alpha": {"b": 2, "a": 1}}'
    key = insert_key(engine, world["a"], world["user_a"], status=201, body=text)

    assert scalar(engine, "SELECT response_body::text FROM idempotency_keys WHERE id = :id", id=key) == text


@pytest.mark.parametrize(
    "fields, constraint",
    [
        ({"key": ""}, "ck_idempotency_keys_key_not_empty"),
        ({"request_hash": "not-a-hash"}, "ck_idempotency_keys_request_hash_is_sha256"),
        ({"status": 201}, "ck_idempotency_keys_response_complete"),
        ({"body": {"id": 1}}, "ck_idempotency_keys_response_complete"),
        # Errors are never stored
        ({"status": 409, "body": {"error": {}}}, "ck_idempotency_keys_response_status_success"),
    ],
)
def test_idempotency_key_checks(engine, world, fields, constraint):  # noqa: F811
    with pytest.raises(IntegrityError, match=constraint):
        insert_key(engine, world["a"], world["user_a"], **fields)


def test_keys_are_unique_per_user_not_overall(engine, world):  # noqa: F811
    w = world
    insert_key(engine, w["a"], w["user_a"], key="same")
    # Another user (here in another pharmacy) can use the same key
    insert_key(engine, w["b"], w["user_b"], key="same")

    with pytest.raises(IntegrityError, match="uq_idempotency_keys_user_id_key"):
        insert_key(engine, w["a"], w["user_a"], key="same")


def test_a_key_cant_name_another_pharmacys_user(engine, world):  # noqa: F811
    with pytest.raises(IntegrityError, match="fk_idempotency_keys_user_id_users"):
        insert_key(engine, world["a"], world["user_b"])
