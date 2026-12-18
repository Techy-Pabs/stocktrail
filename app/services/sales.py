"""Selling, with first expired first out (FEFO) allocation.

Every function takes the pharmacy and the seller from the caller (the logged
in user), never from the request.

The one rule anything that takes stock away must follow: lock the product
rows first (SELECT ... FOR UPDATE, in product id order), then read the
quantities. Two sales of the same product then happen one after the other,
and the second sees what the first took. (Anything that only ADDS stock,
such as a receipt or a return, needs no product lock: the most a sale
running at the same time can miss is stock that hasn't arrived yet.)

This depends on the READ COMMITTED isolation level (set in
app/db/session.py). There, every statement sees everything committed before
IT started, not before the transaction started. A sale that waited for
another sale's lock reads the batches after the wait, so it sees what the
other sale took. Under REPEATABLE READ it would still see the stock as it was
before it waited, and could sell units that are already gone.
"""

import uuid
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date
from typing import Any

from sqlalchemy import Select, func, select
from sqlalchemy.orm import Session

from app.core.errors import InsufficientStock, invalid_body
from app.models import (
    Batch,
    Customer,
    MovementType,
    PaymentMethod,
    Product,
    ReturnLine,
    Role,
    Sale,
    SaleLine,
    StockMovement,
    StockReceipt,
    User,
)
from app.schemas.sales import CreateSaleRequest
from app.services import stock

INSUFFICIENT_STOCK_MESSAGE = "There isn't enough sellable stock for every line, so nothing was sold"


@dataclass(frozen=True)
class BatchRoom:
    """How much of a line a batch can take part in: for a sale, what's left
    in it to sell; for a return, how much sold from it can go back."""

    batch_id: uuid.UUID
    quantity: int


def _lock_products(db: Session, pharmacy_id: uuid.UUID, product_ids: set[uuid.UUID]) -> dict[uuid.UUID, Product]:
    """Load the sale's products and lock their rows until the transaction ends,
    in ONE query.

    ORDER BY id makes every sale lock its products in the same order, so two
    sales can't each hold one product while waiting for the other's (a
    deadlock): whichever gets the lowest id first goes first. PostgreSQL locks
    the rows as it returns them, after sorting, so this order is the locking
    order.
    """
    return {
        product.id: product
        for product in db.scalars(
            select(Product)
            .where(Product.pharmacy_id == pharmacy_id, Product.id.in_(product_ids))
            .order_by(Product.id)
            .with_for_update()
        )
    }


def _check_sale(db: Session, user: User, body: CreateSaleRequest) -> dict[uuid.UUID, Product]:
    """Every rule that needs the database. Collects all the problems and raises
    them together as one 422, or returns the (now locked) products."""
    problems: list[tuple[tuple[str | int, ...], str]] = []

    first_line: dict[uuid.UUID, int] = {}
    for position, line in enumerate(body.lines):
        if line.product_id in first_line:
            problems.append(
                (
                    ("lines", position, "product_id"),
                    f"This product is already on lines[{first_line[line.product_id]}]: "
                    "send it as one line with the total quantity",
                )
            )
        else:
            first_line[line.product_id] = position

    products = _lock_products(db, user.pharmacy_id, set(first_line))
    for position, line in enumerate(body.lines):
        product = products.get(line.product_id)
        # Another pharmacy's product isn't loaded at all, so it gets exactly this message too
        if product is None:
            problems.append((("lines", position, "product_id"), "Product not found"))
        elif not product.is_active:
            problems.append((("lines", position, "product_id"), "This product is archived; restore it to sell it"))

    if body.customer_id is not None:
        customer = db.scalar(
            select(Customer).where(Customer.id == body.customer_id, Customer.pharmacy_id == user.pharmacy_id)
        )
        if customer is None:
            problems.append((("customer_id",), "Customer not found"))
        elif not customer.is_active:
            problems.append((("customer_id",), "This customer is archived; restore them to sell to them"))

    if problems:
        raise invalid_body(problems)
    return products


def _sellable_batches(
    db: Session, pharmacy_id: uuid.UUID, product_ids: set[uuid.UUID], today: date
) -> dict[uuid.UUID, list[BatchRoom]]:
    """Each product's sellable batches in FEFO_ORDER, for all products in ONE query."""
    query = stock.batches_query(pharmacy_id, product_ids, sellable_on=today).order_by(*stock.FEFO_ORDER)
    batches: dict[uuid.UUID, list[BatchRoom]] = {product_id: [] for product_id in product_ids}
    for batch, _, left in db.execute(query):
        batches[batch.product_id].append(BatchRoom(batch.id, int(left)))
    return batches


def allocate(quantity: int, batches: list[BatchRoom]) -> list[tuple[uuid.UUID, int]] | None:
    """Spread quantity over the batches in the order given: as much as the
    first batch has room for, then the next, and so on. Returns (batch id,
    quantity) for each batch used, or None if they don't have enough room
    between them. Selling passes batches in FEFO order; returns pass them in
    the reverse."""
    taken = []
    needed = quantity
    for batch in batches:
        if needed == 0:
            break
        take = min(needed, batch.quantity)
        taken.append((batch.batch_id, take))
        needed -= take
    return taken if needed == 0 else None


def create_sale(db: Session, user: User, body: CreateSaleRequest) -> dict[str, Any]:
    """Sell, in the caller's transaction:

    1. Lock the products (in id order) and check them and the customer.
    2. Read each product's sellable batches, now that no other sale can change them.
    3. Allocate each line across its batches, soonest expiry first.
    4. If any line is short, raise InsufficientStock (409) listing every short line.
    5. Save the sale, its lines and one sold movement per batch used.

    Doesn't commit: the caller does (the route, through run_once in
    app/core/idempotency.py, after storing the response with its key). The
    commit releases the locks; if anything goes wrong, the caller's rollback
    undoes everything and releases them too. Returns the sale as load_sale does.
    """
    products = _check_sale(db, user, body)
    today = stock.pharmacy_today()
    batches = _sellable_batches(db, user.pharmacy_id, set(products), today)

    allocations = []
    short = []
    for position, line in enumerate(body.lines):
        taken = allocate(line.quantity, batches[line.product_id])
        if taken is None:
            short.append(
                {
                    "field": f"lines[{position}].quantity",
                    "product_id": str(line.product_id),
                    "requested": line.quantity,
                    "available": sum(batch.quantity for batch in batches[line.product_id]),
                }
            )
        allocations.append(taken)
    if short:
        raise InsufficientStock(INSUFFICIENT_STOCK_MESSAGE, details=short)

    sale = Sale(
        id=uuid.uuid4(),
        pharmacy_id=user.pharmacy_id,
        customer_id=body.customer_id,
        sold_by=user.id,
        payment_method=body.payment_method,
        total_kobo=0,
    )
    lines = []
    movements = []
    for line_number, (line, taken) in enumerate(zip(body.lines, allocations, strict=True), start=1):
        # The price now, copied onto the line: a later price change won't touch this sale
        price = products[line.product_id].selling_price_kobo
        sale_line = SaleLine(
            id=uuid.uuid4(),
            pharmacy_id=user.pharmacy_id,
            sale_id=sale.id,
            line_number=line_number,
            product_id=line.product_id,
            quantity=line.quantity,
            unit_price_kobo=price,
            # Python ints never overflow; the column is a BIGINT
            line_total_kobo=line.quantity * price,
        )
        lines.append(sale_line)
        movements += [
            StockMovement(
                pharmacy_id=user.pharmacy_id,
                product_id=line.product_id,
                batch_id=batch_id,
                movement_type=MovementType.SOLD,
                quantity=-quantity,
                sale_line_id=sale_line.id,
                created_by=user.id,
            )
            for batch_id, quantity in taken
        ]
    sale.total_kobo = sum(sale_line.line_total_kobo for sale_line in lines)

    # In this order because each step's foreign keys point at the one before
    # (as for receipts). flush() sends the rows; only the caller's commit saves them.
    for rows in ([sale], lines, movements):
        db.add_all(rows)
        db.flush()
    return load_sale(db, user, sale.id)


# --- Reading sales ------------------------------------------------------------------


def _visible_sales(user: User) -> Select:
    """The sales this user may see, with the seller's and customer's names:
    the whole pharmacy's for owners and managers, only their own for staff."""
    query = (
        select(Sale, User.full_name, Customer.full_name)
        .join(User, User.id == Sale.sold_by)
        .outerjoin(Customer, Customer.id == Sale.customer_id)
        .where(Sale.pharmacy_id == user.pharmacy_id)
    )
    if user.role == Role.STAFF:
        query = query.where(Sale.sold_by == user.id)
    return query


def _header(sale: Sale, seller_name: str, customer_name: str | None) -> dict[str, Any]:
    return {
        "id": sale.id,
        "customer": {"id": sale.customer_id, "full_name": customer_name} if sale.customer_id else None,
        "sold_by": {"id": sale.sold_by, "full_name": seller_name},
        "payment_method": sale.payment_method,
        "sold_at": sale.sold_at,
        "total_kobo": sale.total_kobo,
    }


def load_sale(db: Session, user: User, sale_id: uuid.UUID) -> dict[str, Any] | None:
    """One sale with its lines, where each line's stock came from and how
    much of it has come back, or None if this user can't see it. Four
    queries, however many lines."""
    row = db.execute(_visible_sales(user).where(Sale.id == sale_id)).first()
    if row is None:
        return None
    sale, seller_name, customer_name = row

    lines = db.execute(
        select(SaleLine, Product.name, Product.barcode, Product.unit)
        .join(Product, Product.id == SaleLine.product_id)
        .where(SaleLine.pharmacy_id == sale.pharmacy_id, SaleLine.sale_id == sale.id)
        .order_by(SaleLine.line_number)
    ).all()

    # Every line's batches at once, in the FEFO order they were taken in
    taken: dict[uuid.UUID, list[dict[str, Any]]] = {line.id: [] for line, *_ in lines}
    for movement, batch in db.execute(
        select(StockMovement, Batch)
        .join(Batch, Batch.id == StockMovement.batch_id)
        .join(StockReceipt, StockReceipt.id == Batch.receipt_id)
        .where(StockMovement.pharmacy_id == sale.pharmacy_id, StockMovement.sale_line_id.in_(taken))
        .order_by(*stock.FEFO_ORDER)
    ).all():
        taken[movement.sale_line_id].append(
            {
                "batch_id": batch.id,
                "batch_number": batch.batch_number,
                "expiry_date": batch.expiry_date,
                # Stored negative (stock went out); shown as the amount sold
                "quantity": -movement.quantity,
            }
        )

    returned = returned_quantities(db, sale.pharmacy_id, taken)

    return _header(sale, seller_name, customer_name) | {
        "lines": [
            {
                "id": line.id,
                "product_id": line.product_id,
                "product_name": name,
                "barcode": barcode,
                "unit": unit,
                "quantity": line.quantity,
                "unit_price_kobo": line.unit_price_kobo,
                "line_total_kobo": line.line_total_kobo,
                "quantity_returned": returned.get(line.id, 0),
                "allocations": taken[line.id],
            }
            for line, name, barcode, unit in lines
        ]
    }


def returned_quantities(
    db: Session, pharmacy_id: uuid.UUID, sale_line_ids: Iterable[uuid.UUID]
) -> dict[uuid.UUID, int]:
    """How many units of each sale line have been returned so far, in ONE
    query. Lines with nothing returned are left out (read them as 0)."""
    wanted = set(sale_line_ids)
    if not wanted:
        return {}
    rows = db.execute(
        select(ReturnLine.sale_line_id, func.sum(ReturnLine.quantity))
        .where(ReturnLine.pharmacy_id == pharmacy_id, ReturnLine.sale_line_id.in_(wanted))
        .group_by(ReturnLine.sale_line_id)
    ).all()
    return {sale_line_id: int(quantity) for sale_line_id, quantity in rows}


def sales_query(
    user: User,
    *,
    customer_id: uuid.UUID | None = None,
    sold_by: uuid.UUID | None = None,
    payment_method: PaymentMethod | None = None,
    from_date: date | None = None,
    to_date: date | None = None,
) -> Select:
    """The sales this user may see, matching the filters (no order: the
    caller sorts). Dates are whole days in the pharmacies' time zone."""
    query = _visible_sales(user)
    if customer_id is not None:
        query = query.where(Sale.customer_id == customer_id)
    if sold_by is not None:
        query = query.where(Sale.sold_by == sold_by)
    if payment_method is not None:
        query = query.where(Sale.payment_method == payment_method)
    return stock.in_date_range(query, Sale.sold_at, from_date, to_date)


def sale_summaries(db: Session, page_rows: list) -> list[dict[str, Any]]:
    """The page's sales with each one's line count, in ONE extra query."""
    sale_ids = [row[0].id for row in page_rows]
    counts: dict[uuid.UUID, int] = {}
    if sale_ids:
        counts = dict(
            db.execute(
                select(SaleLine.sale_id, func.count(SaleLine.id))
                .where(SaleLine.sale_id.in_(sale_ids))
                .group_by(SaleLine.sale_id)
            ).all()
        )
    return [
        _header(sale, seller_name, customer_name) | {"line_count": counts.get(sale.id, 0)}
        for sale, seller_name, customer_name in page_rows
    ]
