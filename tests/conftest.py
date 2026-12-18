"""Shared test fixtures.

Tests use their own database (the development database name + "_test").
Its tables are built by running the real Alembic migrations, so the tests
check the same schema (constraints included) that production gets. Every
table is emptied before each test.
"""

import pytest
from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url
from sqlalchemy.orm import sessionmaker

from app.core.config import settings
from app.core.security import hash_password
from app.db.session import ENGINE_OPTIONS
from app.dependencies import get_db
from app.main import app
from app.models import Pharmacy, Product, ProductForm, Role, Supplier, User

DEV_DATABASE_URL = make_url(settings.database_url)
TEST_DATABASE_URL = DEV_DATABASE_URL.set(database=f"{DEV_DATABASE_URL.database}_test")
assert TEST_DATABASE_URL.database != DEV_DATABASE_URL.database

DEFAULT_PASSWORD = "correct-horse-battery"


def _create_test_database_if_missing() -> None:
    # Connect to PostgreSQL's built-in "postgres" database to create ours
    admin_engine = create_engine(DEV_DATABASE_URL.set(database="postgres"), isolation_level="AUTOCOMMIT")
    with admin_engine.connect() as conn:
        exists = conn.scalar(
            text("SELECT 1 FROM pg_database WHERE datname = :name"),
            {"name": TEST_DATABASE_URL.database},
        )
        if not exists:
            conn.execute(text(f'CREATE DATABASE "{TEST_DATABASE_URL.database}"'))
    admin_engine.dispose()


def alembic_config() -> Config:
    """Alembic settings pointing at the test database, never the real one."""
    config = Config("alembic.ini")
    url = TEST_DATABASE_URL.render_as_string(hide_password=False)
    config.set_main_option("sqlalchemy.url", url.replace("%", "%%"))
    return config


@pytest.fixture(scope="session")
def engine():
    """Create the test database and migrate it once per test run."""
    _create_test_database_if_missing()
    # The app's own engine options, so tests run at the app's isolation level
    engine = create_engine(TEST_DATABASE_URL, **ENGINE_OPTIONS)
    # Start from nothing, so a schema left over from an older run can't hide a migration bug
    with engine.begin() as conn:
        conn.execute(text("DROP SCHEMA public CASCADE"))
        conn.execute(text("CREATE SCHEMA public"))
    command.upgrade(alembic_config(), "head")
    yield engine
    engine.dispose()


@pytest.fixture
def session_factory(engine):
    """Empty every table before each test, so each test starts clean."""
    with engine.begin() as conn:
        conn.execute(text("TRUNCATE users, pharmacies CASCADE"))
    return sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)


@pytest.fixture
def db(session_factory):
    """A database session for tests to check what was saved."""
    session = session_factory()
    yield session
    session.close()


@pytest.fixture
def client(session_factory):
    """A TestClient whose requests use the test database."""

    def get_test_db():
        session = session_factory()
        try:
            yield session
        finally:
            session.close()

    app.dependency_overrides[get_db] = get_test_db
    with TestClient(app) as test_client:
        yield test_client
    app.dependency_overrides.clear()


@pytest.fixture
def quiet_client(session_factory):
    """Like client, but an unexpected error becomes the 500 response a real
    client would get, instead of being raised inside the test."""

    def get_test_db():
        session = session_factory()
        try:
            yield session
        finally:
            session.close()

    app.dependency_overrides[get_db] = get_test_db
    with TestClient(app, raise_server_exceptions=False) as test_client:
        yield test_client
    app.dependency_overrides.clear()


# Hashed once: Argon2 is slow on purpose, and some tests create many users
DEFAULT_PASSWORD_HASH = hash_password(DEFAULT_PASSWORD)


@pytest.fixture
def make_pharmacy(db):
    """make_pharmacy(name) -> a saved Pharmacy."""

    def _make_pharmacy(name="Ada Pharmacy"):
        pharmacy = Pharmacy(name=name)
        db.add(pharmacy)
        db.commit()
        return pharmacy

    return _make_pharmacy


@pytest.fixture
def make_user(db):
    """make_user(pharmacy, role=..., ...) -> a saved User whose password is DEFAULT_PASSWORD."""
    counter = iter(range(1, 10_000))

    def _make_user(pharmacy, role=Role.STAFF, email=None, full_name=None, is_active=True):
        n = next(counter)
        user = User(
            pharmacy_id=pharmacy.id,
            email=email or f"user{n}@{pharmacy.name.lower().replace(' ', '-')}.example.com",
            full_name=full_name or f"User {n}",
            role=role,
            is_active=is_active,
            password_hash=DEFAULT_PASSWORD_HASH,
        )
        db.add(user)
        db.commit()
        return user

    return _make_user


@pytest.fixture
def make_product(db):
    """make_product(pharmacy, name=..., ...) -> a saved Product (barcode already normalized)."""

    def _make_product(pharmacy, name="Paracetamol 500 mg Tablets", **fields):
        product = Product(
            pharmacy_id=pharmacy.id,
            name=name,
            form=fields.pop("form", ProductForm.TABLET),
            selling_price_kobo=fields.pop("selling_price_kobo", 50000),
            **fields,
        )
        db.add(product)
        db.commit()
        return product

    return _make_product


@pytest.fixture
def make_supplier(db):
    """make_supplier(pharmacy, name=..., ...) -> a saved Supplier."""

    def _make_supplier(pharmacy, name="Mainland Pharma Distributors Ltd", **fields):
        supplier = Supplier(pharmacy_id=pharmacy.id, name=name, **fields)
        db.add(supplier)
        db.commit()
        return supplier

    return _make_supplier


@pytest.fixture
def make_receipt(db):
    """make_receipt(user, [line, ...], **fields) -> the saved receipt (as load_receipt returns it).

    Goes through the real receiving service. Each line is a dict with at least
    product (a Product) and quantity; batch_number, expiry_date and
    unit_cost_kobo have defaults.
    """
    from app.schemas.stock import CreateReceiptRequest
    from app.services import stock

    def _make_receipt(user, lines, **fields):
        body = CreateReceiptRequest(
            lines=[
                {
                    "product_id": line["product"].id,
                    "batch_number": line.get("batch_number", "PA2611"),
                    "expiry_date": line.get("expiry_date"),
                    "quantity": line["quantity"],
                    "unit_cost_kobo": line.get("unit_cost_kobo", 35000),
                }
                for line in lines
            ],
            **fields,
        )
        return stock.create_receipt(db, user, body)

    return _make_receipt


@pytest.fixture
def add_movement(engine):
    """add_movement(batch_id, product_id, pharmacy_id, user_id, movement_type, quantity) -> saves one
    ledger row with raw SQL (no API for adjustments or write-offs yet). reason
    and created_at (default: now) are optional.

    A sold movement must name a sale line, and a returned one a return line,
    so for those this first saves a one-line sale (price 0) to hang it on,
    and for "returned" a one-line return of it too. To test real selling and
    returns, use the API."""

    def _add_movement(
        batch_id, product_id, pharmacy_id, user_id, movement_type, quantity, reason=None, created_at=None
    ):
        with engine.begin() as conn:
            sale_line_id = return_line_id = None
            if movement_type in ("sold", "returned"):
                ids = {"pharmacy": pharmacy_id, "user": user_id, "product": product_id, "quantity": abs(quantity)}
                ids["sale"] = conn.scalar(
                    text(
                        "INSERT INTO sales (pharmacy_id, sold_by, payment_method, total_kobo) "
                        "VALUES (:pharmacy, :user, 'cash', 0) RETURNING id"
                    ),
                    ids,
                )
                sale_line_id = conn.scalar(
                    text(
                        "INSERT INTO sale_lines (pharmacy_id, sale_id, line_number, product_id, quantity, "
                        "unit_price_kobo, line_total_kobo) VALUES (:pharmacy, :sale, 1, :product, :quantity, 0, 0) "
                        "RETURNING id"
                    ),
                    ids,
                )
            if movement_type == "returned":
                ids["sale_line"] = sale_line_id
                ids["return"] = conn.scalar(
                    text(
                        "INSERT INTO sale_returns (pharmacy_id, sale_id, processed_by, reason, refund_total_kobo) "
                        "VALUES (:pharmacy, :sale, :user, 'Test return', 0) RETURNING id"
                    ),
                    ids,
                )
                return_line_id = conn.scalar(
                    text(
                        "INSERT INTO return_lines (pharmacy_id, return_id, sale_id, line_number, sale_line_id, "
                        "product_id, quantity, refund_kobo) "
                        "VALUES (:pharmacy, :return, :sale, 1, :sale_line, :product, :quantity, 0) "
                        "RETURNING id"
                    ),
                    ids,
                )
                # The movement points at the return line, not the sale line
                sale_line_id = None
            conn.execute(
                text(
                    "INSERT INTO stock_movements (pharmacy_id, product_id, batch_id, movement_type, quantity, "
                    "created_by, reason, created_at, sale_line_id, return_line_id) "
                    "VALUES (:pharmacy, :product, :batch, :type, :quantity, :user, :reason, "
                    "COALESCE(CAST(:created_at AS timestamptz), now()), :sale_line, :return_line)"
                ),
                {
                    "pharmacy": pharmacy_id, "product": product_id, "batch": batch_id,
                    "type": movement_type, "quantity": quantity, "user": user_id,
                    "reason": reason, "created_at": created_at, "sale_line": sale_line_id,
                    "return_line": return_line_id,
                },
            )  # fmt: skip

    return _add_movement


@pytest.fixture
def freeze_now(monkeypatch):
    """freeze_now(moment) -> the stock service's clock says it is that moment.
    Everything that asks what "today" is (expiry, sellable stock, selling)
    goes through it, so a test can stand either side of midnight in Lagos."""
    from datetime import datetime

    from app.services import stock

    def _freeze(moment):
        class FrozenDatetime(datetime):
            @classmethod
            def now(cls, tz=None):
                return moment.astimezone(tz)

        monkeypatch.setattr(stock, "datetime", FrozenDatetime)

    return _freeze


@pytest.fixture
def register(client):
    """register(email=..., ...) -> the response from POST /api/v1/auth/register."""

    def _register(
        email="ada@example.com",
        password=DEFAULT_PASSWORD,
        pharmacy_name="Ada Pharmacy",
        full_name="Ada Obi",
        **extra,
    ):
        body = {"pharmacy_name": pharmacy_name, "full_name": full_name, "email": email, "password": password}
        return client.post("/api/v1/auth/register", json=body | extra)

    return _register


@pytest.fixture
def login(client):
    """login(email, password) -> the response from POST /api/v1/auth/login."""

    def _login(email="ada@example.com", password=DEFAULT_PASSWORD):
        return client.post("/api/v1/auth/login", json={"email": email, "password": password})

    return _login


@pytest.fixture
def auth_headers(register, login):
    """auth_headers(email, password) -> registers and logs in, returns the Bearer header."""

    def _auth_headers(email="ada@example.com", password=DEFAULT_PASSWORD):
        assert register(email=email, password=password).status_code == 201
        response = login(email, password)
        assert response.status_code == 200
        return {"Authorization": f"Bearer {response.json()['access_token']}"}

    return _auth_headers
