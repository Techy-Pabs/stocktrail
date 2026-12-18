"""Fill a database with a made-up pharmacy for the live demo.

    DEMO_PASSWORD=... python -m app.scripts.seed_demo

Safe to run again: every row is looked up first (users by email, suppliers
and customers by name, products by barcode, receipts by reference) and only
what's missing is added. The sales and the return go through the same
Idempotency-Key handling as the API, with fixed keys, so a second run
finds them already done instead of selling twice.

Everything here is fictional: the pharmacy, the people, the suppliers and
their phone numbers. Products are common medicines with in-store barcodes
(EAN-13 starting with 2, a range kept for a shop's own codes).

The three passwords come from DEMO_PASSWORD, never from this file. Add the
three emails to DEMO_ACCOUNT_EMAILS on the server so visitors can't lock
each other out by changing them.
"""

import json
import os
import uuid
from collections import Counter
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from sqlalchemy import Text, cast, select
from sqlalchemy.engine import make_url
from sqlalchemy.orm import Session

from app.core.barcodes import gtin_check_digit
from app.core.config import settings
from app.core.idempotency import KeyedRequest, run_once
from app.db.session import SessionLocal
from app.models import (
    Batch,
    Customer,
    IdempotencyKey,
    MovementType,
    PaymentMethod,
    Product,
    ProductForm,
    Role,
    StockMovement,
    StockReceipt,
    Supplier,
    User,
)
from app.schemas.returns import CreateReturnRequest, ReturnResponse
from app.schemas.sales import CreateSaleRequest, SaleResponse
from app.schemas.stock import CreateReceiptRequest
from app.services import customers, products, returns, sales, stock, suppliers
from app.services.registration import register_pharmacy_with_owner
from app.services.stock import pharmacy_today
from app.services.users import create_user

PHARMACY_NAME = "Demo Community Pharmacy"
PASSWORD_MIN, PASSWORD_MAX = 8, 128  # the same rule as every other password


@dataclass(frozen=True)
class DemoUser:
    email: str
    full_name: str
    role: Role


OWNER = DemoUser("owner@demo.stocktrail.example", "Adaeze Okafor (demo owner)", Role.OWNER)
MANAGER = DemoUser("manager@demo.stocktrail.example", "Tunde Bakare (demo manager)", Role.MANAGER)
STAFF = DemoUser("staff@demo.stocktrail.example", "Halima Yusuf (demo staff)", Role.STAFF)
DEMO_USERS = (OWNER, MANAGER, STAFF)

SUPPLIERS = [
    {
        "name": "Demo Lagos Pharma Distributors",
        "phone": "+234 800 000 0101",
        "email": "orders@lagos-pharma.demo.stocktrail.example",
        "address": "12 Example Street, Idumota, Lagos (fictional)",
    },
    {
        "name": "Demo Onitsha Medical Wholesale",
        "phone": "+234 800 000 0102",
        "email": "sales@onitsha-medical.demo.stocktrail.example",
        "address": "4 Sample Road, Head Bridge, Onitsha (fictional)",
    },
    {
        "name": "Demo Kano Healthcare Supplies",
        "phone": "+234 800 000 0103",
        "email": "info@kano-health.demo.stocktrail.example",
        "address": "7 Placeholder Avenue, Sabon Gari, Kano (fictional)",
    },
]

CUSTOMERS = [
    {"full_name": "Chinedu Eze (demo)", "phone": "+234 800 000 0201"},
    {"full_name": "Funmilayo Adeyemi (demo)", "phone": "+234 800 000 0202"},
    {"full_name": "Ibrahim Musa (demo)", "phone": "+234 800 000 0203"},
    {"full_name": "Ngozi Nwosu (demo)", "email": "ngozi@demo.stocktrail.example"},
]


def store_barcode(number: int) -> str:
    """An in-store EAN-13: "2", eleven digits, then the check digit."""
    digits = f"2{number:011d}"
    return digits + str(gtin_check_digit(digits))


# (short name used below, product fields). Prices are in kobo: 150000 is N1,500.
PRODUCTS = {
    "paracetamol": dict(name="Paracetamol 500mg Tablets", generic_name="Paracetamol", strength="500mg",
                        form=ProductForm.TABLET, unit="card of 12", reorder_level=20, selling_price_kobo=30000),
    "ibuprofen": dict(name="Ibuprofen 400mg Tablets", generic_name="Ibuprofen", strength="400mg",
                      form=ProductForm.TABLET, unit="card of 10", reorder_level=10, selling_price_kobo=50000),
    "artemether": dict(name="Artemether/Lumefantrine 80/480mg Tablets", generic_name="Artemether + Lumefantrine",
                       strength="80/480mg", form=ProductForm.TABLET, unit="pack of 6", reorder_level=10,
                       selling_price_kobo=250000),
    "amoxicillin": dict(name="Amoxicillin 500mg Capsules", generic_name="Amoxicillin", strength="500mg",
                        form=ProductForm.CAPSULE, unit="pack of 21", reorder_level=8, selling_price_kobo=180000),
    "amoxicillin_syrup": dict(name="Amoxicillin 125mg/5ml Suspension", generic_name="Amoxicillin",
                              strength="125mg/5ml", form=ProductForm.SUSPENSION, unit="100ml bottle",
                              reorder_level=5, selling_price_kobo=150000),
    "metronidazole": dict(name="Metronidazole 400mg Tablets", generic_name="Metronidazole", strength="400mg",
                          form=ProductForm.TABLET, unit="card of 10", reorder_level=10, selling_price_kobo=40000),
    "ciprofloxacin": dict(name="Ciprofloxacin 500mg Tablets", generic_name="Ciprofloxacin", strength="500mg",
                          form=ProductForm.TABLET, unit="card of 10", reorder_level=5, selling_price_kobo=120000),
    "ors": dict(name="Oral Rehydration Salts", generic_name="ORS (low osmolarity)", strength="20.5g",
                form=ProductForm.OTHER, unit="sachet", reorder_level=30, selling_price_kobo=20000),
    "zinc": dict(name="Zinc Sulphate 20mg Dispersible Tablets", generic_name="Zinc sulphate", strength="20mg",
                 form=ProductForm.TABLET, unit="card of 10", reorder_level=10, selling_price_kobo=35000),
    "vitamin_c": dict(name="Vitamin C 100mg Tablets", generic_name="Ascorbic acid", strength="100mg",
                      form=ProductForm.TABLET, unit="tin of 100", reorder_level=5, selling_price_kobo=80000),
    "ferrous": dict(name="Ferrous Sulphate 200mg Tablets", generic_name="Ferrous sulphate", strength="200mg",
                    form=ProductForm.TABLET, unit="tin of 100", reorder_level=5, selling_price_kobo=70000),
    "metformin": dict(name="Metformin 500mg Tablets", generic_name="Metformin", strength="500mg",
                      form=ProductForm.TABLET, unit="pack of 28", reorder_level=10, selling_price_kobo=150000),
    "amlodipine": dict(name="Amlodipine 5mg Tablets", generic_name="Amlodipine", strength="5mg",
                       form=ProductForm.TABLET, unit="pack of 28", reorder_level=10, selling_price_kobo=200000),
    "loratadine": dict(name="Loratadine 10mg Tablets", generic_name="Loratadine", strength="10mg",
                       form=ProductForm.TABLET, unit="card of 10", reorder_level=5, selling_price_kobo=60000),
    "salbutamol": dict(name="Salbutamol 100mcg Inhaler", generic_name="Salbutamol", strength="100mcg/dose",
                       form=ProductForm.INHALER, unit="inhaler", reorder_level=3, selling_price_kobo=450000),
    "cough_syrup": dict(name="Chesty Cough Syrup", generic_name="Guaifenesin", strength="100mg/5ml",
                        form=ProductForm.SYRUP, unit="100ml bottle", reorder_level=5, selling_price_kobo=130000),
}  # fmt: skip
for _number, _fields in enumerate(PRODUCTS.values(), start=1):
    _fields["barcode"] = store_barcode(_number)

# Deliveries, oldest first: (reference, supplier, days ago, [(product, batch, days until expiry, quantity, cost)])
RECEIPTS = [
    ("DEMO-RCPT-001", 0, 60, [
        ("paracetamol", "PCM2401", 540, 120, 18000),
        ("ibuprofen", "IBU2402", 480, 60, 30000),
        ("artemether", "ART2403", 400, 40, 160000),
        ("amoxicillin", "AMX2404", 365, 30, 110000),
        ("vitamin_c", "VTC2405", 600, 20, 50000),
        ("ferrous", "FER2406", 500, 15, 40000),
    ]),
    ("DEMO-RCPT-002", 1, 30, [
        ("metronidazole", "MTZ2411", 420, 50, 22000),
        ("ciprofloxacin", "CIP2412", 380, 25, 75000),
        ("ors", "ORS2413", 21, 60, 11000),  # expires within 30 days: shows up as expiring soon
        ("zinc", "ZNC2414", 450, 40, 20000),
        ("amoxicillin_syrup", "AMS2415", 200, 20, 90000),
    ]),
    ("DEMO-RCPT-003", 2, 7, [
        ("metformin", "MET2421", 700, 30, 95000),
        ("amlodipine", "AML2422", 650, 30, 130000),
        ("loratadine", "LOR2423", 550, 25, 35000),
        ("salbutamol", "SAL2424", 330, 8, 300000),
        ("cough_syrup", "CGH2425", 300, 18, 80000),
        ("ors", "ORS2426", 500, 80, 11000),  # a newer ORS batch: sales use the older one first
    ]),
]  # fmt: skip

# A delivery from long ago whose stock has since expired: (reference, supplier, days ago, line)
EXPIRED_RECEIPT = ("DEMO-RCPT-000", 1, 200, ("cough_syrup", "CGH2350", -10, 6, 75000))

# (Idempotency-Key, customer index or None, payment method, [(product, quantity)])
SALES = [
    ("demo-seed-sale-1", 0, PaymentMethod.CASH, [("paracetamol", 3), ("vitamin_c", 1)]),
    ("demo-seed-sale-2", 1, PaymentMethod.TRANSFER, [("artemether", 1), ("ors", 4), ("zinc", 1)]),
    ("demo-seed-sale-3", None, PaymentMethod.POS, [("amoxicillin", 1), ("loratadine", 2)]),
    ("demo-seed-sale-4", 2, PaymentMethod.TRANSFER, [("metformin", 2), ("amlodipine", 1)]),
    ("demo-seed-sale-5", None, PaymentMethod.CASH, [("ibuprofen", 2), ("ors", 2)]),
    ("demo-seed-sale-6", 3, PaymentMethod.POS, [("salbutamol", 1), ("cough_syrup", 1)]),
]
# The first sale's customer brings one card of paracetamol back
RETURN_KEY, RETURN_SALE_KEY, RETURN_REASON, RETURN_PRODUCT, RETURN_QUANTITY = (
    "demo-seed-return-1",
    "demo-seed-sale-1",
    "Bought too many",
    "paracetamol",
    1,
)

SALE_ENDPOINT = "POST /api/v1/sales"
RETURN_ENDPOINT = "POST /api/v1/sales/{sale_id}/returns"


def check_password(password: str | None) -> str:
    if not password:
        raise SystemExit("Set DEMO_PASSWORD to the password the three demo accounts should have.")
    if not PASSWORD_MIN <= len(password) <= PASSWORD_MAX:
        raise SystemExit(f"DEMO_PASSWORD must be {PASSWORD_MIN} to {PASSWORD_MAX} characters long.")
    return password


def _user(db: Session, email: str) -> User | None:
    return db.scalar(select(User).where(User.email == email))


def _seed_users(db: Session, password: str, added: Counter) -> dict[Role, User]:
    owner = _user(db, OWNER.email)
    if owner is None:
        owner = register_pharmacy_with_owner(
            db, pharmacy_name=PHARMACY_NAME, full_name=OWNER.full_name, email=OWNER.email, password=password
        )
        added["pharmacy"] += 1
        added["users"] += 1
    users = {Role.OWNER: owner}
    for demo in (MANAGER, STAFF):
        user = _user(db, demo.email)
        if user is None:
            user = create_user(
                db,
                pharmacy_id=owner.pharmacy_id,
                email=demo.email,
                full_name=demo.full_name,
                role=demo.role,
                password=password,
            )
            added["users"] += 1
        elif user.pharmacy_id != owner.pharmacy_id:
            raise SystemExit(f"{demo.email} belongs to a different pharmacy; refusing to continue.")
        users[demo.role] = user
    return users


def _seed_suppliers(db: Session, pharmacy_id: uuid.UUID, added: Counter) -> list[Supplier]:
    found = []
    for fields in SUPPLIERS:
        supplier = db.scalar(
            select(Supplier).where(Supplier.pharmacy_id == pharmacy_id, Supplier.name == fields["name"])
        )
        if supplier is None:
            supplier = suppliers.create_supplier(db, pharmacy_id, dict(fields))
            added["suppliers"] += 1
        found.append(supplier)
    return found


def _seed_products(db: Session, pharmacy_id: uuid.UUID, added: Counter) -> dict[str, Product]:
    found = {}
    for short_name, fields in PRODUCTS.items():
        product = db.scalar(
            select(Product).where(Product.pharmacy_id == pharmacy_id, Product.barcode == fields["barcode"])
        )
        if product is None:
            product = products.create_product(db, pharmacy_id, dict(fields))
            added["products"] += 1
        found[short_name] = product
    return found


def _seed_customers(db: Session, pharmacy_id: uuid.UUID, added: Counter) -> list[Customer]:
    found = []
    for fields in CUSTOMERS:
        customer = db.scalar(
            select(Customer).where(Customer.pharmacy_id == pharmacy_id, Customer.full_name == fields["full_name"])
        )
        if customer is None:
            customer = customers.create_customer(db, pharmacy_id, dict(fields))
            added["customers"] += 1
        found.append(customer)
    return found


def _receipt_exists(db: Session, pharmacy_id: uuid.UUID, reference: str) -> bool:
    return (
        db.scalar(
            select(StockReceipt.id).where(StockReceipt.pharmacy_id == pharmacy_id, StockReceipt.reference == reference)
        )
        is not None
    )


def _seed_expired_receipt(
    db: Session, manager: User, supplier_list: list[Supplier], product_map: dict[str, Product], added: Counter
) -> None:
    """The receiving service rightly refuses stock that has already expired,
    even on a backdated receipt. So this one old delivery is written
    directly: the same receipt, batch and "received" movement rows the
    service writes, dated the day it arrived, months ago."""
    reference, supplier_index, days_ago, (short_name, batch_number, expires_in, quantity, cost) = EXPIRED_RECEIPT
    if _receipt_exists(db, manager.pharmacy_id, reference):
        return
    received_at = datetime.now(UTC) - timedelta(days=days_ago)
    product = product_map[short_name]
    receipt = StockReceipt(
        id=uuid.uuid4(),
        pharmacy_id=manager.pharmacy_id,
        supplier_id=supplier_list[supplier_index].id,
        reference=reference,
        received_at=received_at,
        received_by=manager.id,
        notes="Demo data: an old delivery whose stock has since expired",
        created_at=received_at,
    )
    batch = Batch(
        id=uuid.uuid4(),
        pharmacy_id=manager.pharmacy_id,
        product_id=product.id,
        receipt_id=receipt.id,
        line_number=1,
        batch_number=batch_number,
        expiry_date=pharmacy_today() + timedelta(days=expires_in),
        unit_cost_kobo=cost,
        created_at=received_at,
    )
    movement = StockMovement(
        pharmacy_id=manager.pharmacy_id,
        product_id=product.id,
        batch_id=batch.id,
        movement_type=MovementType.RECEIVED,
        quantity=quantity,
        receipt_id=receipt.id,
        created_by=manager.id,
        created_at=received_at,
    )
    # Flushed in order: the batch refers to the receipt, the movement to both
    for row in (receipt, batch, movement):
        db.add(row)
        db.flush()
    db.commit()
    added["receipts"] += 1


def _seed_receipts(
    db: Session, manager: User, supplier_list: list[Supplier], product_map: dict[str, Product], added: Counter
) -> None:
    _seed_expired_receipt(db, manager, supplier_list, product_map, added)
    today = pharmacy_today()
    for reference, supplier_index, days_ago, lines in RECEIPTS:
        if _receipt_exists(db, manager.pharmacy_id, reference):
            continue
        body = CreateReceiptRequest(
            supplier_id=supplier_list[supplier_index].id,
            reference=reference,
            received_at=datetime.now(UTC) - timedelta(days=days_ago),
            notes="Demo data",
            lines=[
                {
                    "product_id": product_map[short_name].id,
                    "batch_number": batch_number,
                    "expiry_date": today + timedelta(days=expires_in),
                    "quantity": quantity,
                    "unit_cost_kobo": cost,
                }
                for short_name, batch_number, expires_in, quantity, cost in lines
            ],
        )
        stock.create_receipt(db, manager, body)
        added["receipts"] += 1


def _saved_response(db: Session, user: User, key: str) -> dict | None:
    """The response saved with this user's Idempotency-Key, if it was used."""
    body = db.scalar(
        select(cast(IdempotencyKey.response_body, Text)).where(
            IdempotencyKey.user_id == user.id, IdempotencyKey.key == key
        )
    )
    return None if body is None else json.loads(body)


def _once(db: Session, user: User, key: str, endpoint: str, added: Counter, kind: str, make) -> dict:
    """Do an API action once, under a fixed Idempotency-Key, as a client
    would. If the key was used by an earlier run, its saved response is
    returned without rebuilding the request: a visitor may have renamed a
    customer since, which would make the rebuilt request look different."""
    saved = _saved_response(db, user, key)
    if saved is not None:
        return saved
    response = run_once(db, user, KeyedRequest(key=key, endpoint=endpoint), **make())
    added[kind] += 1
    return json.loads(response.body)


def _seed_sales(
    db: Session, users: dict[Role, User], product_map: dict[str, Product], customer_list: list[Customer], added: Counter
) -> None:
    staff, manager = users[Role.STAFF], users[Role.MANAGER]
    sold = {}
    for key, customer_index, method, lines in SALES:

        def make_sale(customer_index=customer_index, method=method, lines=lines) -> dict:
            body = CreateSaleRequest(
                customer_id=None if customer_index is None else customer_list[customer_index].id,
                payment_method=method,
                lines=[{"product_id": product_map[name].id, "quantity": quantity} for name, quantity in lines],
            )
            return {"body": body, "work": lambda: sales.create_sale(db, staff, body), "response_model": SaleResponse}

        sold[key] = _once(db, staff, key, SALE_ENDPOINT, added, "sales", make_sale)

    def make_return() -> dict:
        sale = sold[RETURN_SALE_KEY]
        sale_id = uuid.UUID(sale["id"])
        line = next(line for line in sale["lines"] if line["product_id"] == str(product_map[RETURN_PRODUCT].id))
        body = CreateReturnRequest(
            reason=RETURN_REASON, lines=[{"sale_line_id": line["id"], "quantity": RETURN_QUANTITY}]
        )
        return {
            "body": body,
            "path": {"sale_id": sale_id},
            "work": lambda: returns.create_return(db, manager, sale_id, body),
            "response_model": ReturnResponse,
        }

    _once(db, manager, RETURN_KEY, RETURN_ENDPOINT, added, "returns", make_return)


def seed(db: Session, password: str) -> Counter:
    """Add whatever part of the demo pharmacy is missing. Returns how many
    of each thing were added: all zero when it was already complete."""
    added: Counter = Counter()
    users = _seed_users(db, password, added)
    pharmacy_id = users[Role.OWNER].pharmacy_id
    supplier_list = _seed_suppliers(db, pharmacy_id, added)
    product_map = _seed_products(db, pharmacy_id, added)
    customer_list = _seed_customers(db, pharmacy_id, added)
    _seed_receipts(db, users[Role.MANAGER], supplier_list, product_map, added)
    _seed_sales(db, users, product_map, customer_list, added)
    return added


def main() -> None:
    password = check_password(os.environ.get("DEMO_PASSWORD"))
    url = make_url(settings.database_url)
    # Which database, never the password: so you can see it's the one you meant
    print(f"Database: {url.host}/{url.database}")
    with SessionLocal() as db:
        added = seed(db, password)

    kinds = ("pharmacy", "users", "suppliers", "products", "customers", "receipts", "sales", "returns")
    if any(added.values()):
        print("Added: " + ", ".join(f"{kind} {added[kind]}" for kind in kinds if added[kind]))
    else:
        print("The demo pharmacy is already complete: nothing added.")
    emails = ",".join(user.email for user in DEMO_USERS)
    print(f"Demo logins: {emails.replace(',', ', ')}")
    # The server's DEMO_ACCOUNT_EMAILS matters, not this machine's, so this is
    # a reminder rather than a check
    print(f"On the server, DEMO_ACCOUNT_EMAILS must be: {emails}")


if __name__ == "__main__":
    main()
