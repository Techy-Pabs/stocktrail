"""Database rules added in Slice D: the suppliers table's CHECKs, its unique
name index, its trigger, products.unit, and the (id, pharmacy_id) keys.
Raw SQL skips the API's checks, so these prove the database refuses bad data
on its own."""

import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError


@pytest.fixture
def pharmacy_ids(engine, session_factory):
    with engine.begin() as conn:
        return [
            conn.scalar(text("INSERT INTO pharmacies (name) VALUES (:name) RETURNING id"), {"name": name})
            for name in ("Pharmacy A", "Pharmacy B")
        ]


def insert_supplier(engine, pharmacy_id, name="Mainland Pharma Distributors Ltd", email=None):
    with engine.begin() as conn:
        return conn.scalar(
            text("INSERT INTO suppliers (pharmacy_id, name, email) VALUES (:p, :name, :email) RETURNING id"),
            {"p": pharmacy_id, "name": name, "email": email},
        )


def insert_product(engine, pharmacy_id, **overrides):
    values = {"p": pharmacy_id, "name": "Paracetamol 500 mg Tablets"} | overrides
    columns = ", ".join(["pharmacy_id", "name", "form", "selling_price_kobo", *[k for k in overrides if k != "name"]])
    params = ", ".join([":p", ":name", "'tablet'", "50000", *[f":{k}" for k in overrides if k != "name"]])
    with engine.begin() as conn:
        return conn.scalar(text(f"INSERT INTO products ({columns}) VALUES ({params}) RETURNING id"), values)


# --- suppliers ---------------------------------------------------------------------


def test_valid_supplier_gets_defaults(engine, pharmacy_ids):
    supplier_id = insert_supplier(engine, pharmacy_ids[0])
    with engine.connect() as conn:
        row = conn.execute(
            text("SELECT is_active, created_at = updated_at FROM suppliers WHERE id = :id"), {"id": supplier_id}
        ).one()
    assert tuple(row) == (True, True)


@pytest.mark.parametrize(
    "name, email, constraint",
    [
        ("   ", None, "ck_suppliers_name_not_blank"),
        ("", None, "ck_suppliers_name_not_blank"),
        ("Eko", "Orders@Eko.example.com", "ck_suppliers_email_lowercase"),
    ],
    ids=["blank-name", "empty-name", "uppercase-email"],
)
def test_database_rejects_bad_values(engine, pharmacy_ids, name, email, constraint):
    with pytest.raises(IntegrityError, match=constraint):
        insert_supplier(engine, pharmacy_ids[0], name=name, email=email)


@pytest.mark.parametrize("second", ["Mainland Pharma Distributors Ltd", "MAINLAND PHARMA DISTRIBUTORS LTD"])
def test_name_is_unique_in_a_pharmacy_ignoring_case(engine, pharmacy_ids, second):
    insert_supplier(engine, pharmacy_ids[0])

    with pytest.raises(IntegrityError, match="uq_suppliers_pharmacy_id_lower_name"):
        insert_supplier(engine, pharmacy_ids[0], name=second)


def test_same_name_in_another_pharmacy_is_allowed(engine, pharmacy_ids):
    insert_supplier(engine, pharmacy_ids[0])
    insert_supplier(engine, pharmacy_ids[1], name="MAINLAND PHARMA DISTRIBUTORS LTD")


def test_supplier_needs_a_real_pharmacy(engine, session_factory):
    with pytest.raises(IntegrityError, match="fk_suppliers_pharmacy_id_pharmacies"):
        insert_supplier(engine, "00000000-0000-0000-0000-000000000000")


def test_pharmacy_with_suppliers_cannot_be_deleted(engine, pharmacy_ids):
    insert_supplier(engine, pharmacy_ids[0])

    with pytest.raises(IntegrityError, match="fk_suppliers_pharmacy_id_pharmacies"), engine.begin() as conn:
        conn.execute(text("DELETE FROM pharmacies WHERE id = :id"), {"id": pharmacy_ids[0]})


def test_trigger_sets_supplier_updated_at_even_from_raw_sql(engine, pharmacy_ids):
    supplier_id = insert_supplier(engine, pharmacy_ids[0])
    select_times = text("SELECT created_at, updated_at FROM suppliers WHERE id = :id")
    with engine.connect() as conn:
        created, updated_before = conn.execute(select_times, {"id": supplier_id}).one()

    with engine.begin() as conn:
        conn.execute(
            text("UPDATE suppliers SET phone = '0802', updated_at = '2000-01-01' WHERE id = :id"), {"id": supplier_id}
        )
    with engine.connect() as conn:
        created_after, updated_after = conn.execute(select_times, {"id": supplier_id}).one()

    assert created_after == created
    assert updated_after > updated_before


# --- products.unit -------------------------------------------------------------------


def test_unit_defaults_to_unit_in_the_database(engine, pharmacy_ids):
    product_id = insert_product(engine, pharmacy_ids[0])
    with engine.connect() as conn:
        assert conn.scalar(text("SELECT unit FROM products WHERE id = :id"), {"id": product_id}) == "unit"


@pytest.mark.parametrize("unit", ["", "   "])
def test_database_rejects_blank_unit(engine, pharmacy_ids, unit):
    with pytest.raises(IntegrityError, match="ck_products_unit_not_blank"):
        insert_product(engine, pharmacy_ids[0], unit=unit)


def test_database_rejects_unit_over_30_characters(engine, pharmacy_ids):
    with pytest.raises(Exception, match="value too long"):
        insert_product(engine, pharmacy_ids[0], unit="x" * 31)


# --- (id, pharmacy_id) keys ------------------------------------------------------------


@pytest.mark.parametrize("table", ["products", "suppliers"])
def test_id_pharmacy_id_unique_constraints_exist(engine, table):
    with engine.connect() as conn:
        columns = conn.scalar(
            text(
                "SELECT string_agg(a.attname, ',' ORDER BY array_position(c.conkey, a.attnum)) "
                "FROM pg_constraint c JOIN pg_attribute a ON a.attrelid = c.conrelid AND a.attnum = ANY(c.conkey) "
                "WHERE c.conname = :name AND c.contype = 'u'"
            ),
            {"name": f"uq_{table}_id_pharmacy_id"},
        )
    assert columns == "id,pharmacy_id"


def test_composite_foreign_key_refuses_a_product_from_another_pharmacy(engine, pharmacy_ids):
    """What the (id, pharmacy_id) key is for. A later table (here a throwaway
    stand-in for stock batches) references (product_id, pharmacy_id), so the
    database itself refuses a row whose product is in another pharmacy."""
    pharmacy_a, pharmacy_b = pharmacy_ids
    product_a = insert_product(engine, pharmacy_a)
    product_b = insert_product(engine, pharmacy_b, name="Pharmacy B's own product")
    supplier_a = insert_supplier(engine, pharmacy_a)
    insert = text("INSERT INTO batch_example VALUES (:pharmacy, :product, :supplier)")

    # An ordinary table, created inside a transaction that is always rolled
    # back, so it never really exists. (A TEMP table can't do this:
    # PostgreSQL doesn't let temporary tables reference permanent ones.)
    with engine.connect() as conn:
        transaction = conn.begin()
        try:
            conn.execute(
                text(
                    "CREATE TABLE batch_example ("
                    "  pharmacy_id uuid NOT NULL,"
                    "  product_id uuid NOT NULL,"
                    "  supplier_id uuid,"
                    "  FOREIGN KEY (product_id, pharmacy_id) REFERENCES products (id, pharmacy_id),"
                    "  FOREIGN KEY (supplier_id, pharmacy_id) REFERENCES suppliers (id, pharmacy_id)"
                    ")"
                )
            )

            # Same pharmacy: fine
            conn.execute(insert, {"pharmacy": pharmacy_a, "product": product_a, "supplier": supplier_a})

            # Pharmacy B pointing at pharmacy A's product, or at pharmacy A's supplier: refused
            for row in (
                {"pharmacy": pharmacy_b, "product": product_a, "supplier": None},
                {"pharmacy": pharmacy_b, "product": product_b, "supplier": supplier_a},
            ):
                savepoint = conn.begin_nested()
                with pytest.raises(IntegrityError, match="violates foreign key constraint"):
                    conn.execute(insert, row)
                savepoint.rollback()
        finally:
            transaction.rollback()

    with engine.connect() as conn:
        assert conn.scalar(text("SELECT to_regclass('batch_example')")) is None
