"""Receiving stock, and stock quantities, batches and movements from the ledger.

Every function takes the pharmacy from the caller (the logged in user), never
from the request. Quantities are never stored: they are always SUM(quantity)
over stock_movements.
"""

import uuid
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta
from typing import Any

from sqlalchemy import BigInteger, ColumnElement, Select, and_, cast, func, or_, select
from sqlalchemy.orm import InstrumentedAttribute, Session

from app.core.config import settings
from app.core.errors import invalid_body
from app.models import Batch, MovementType, Product, StockMovement, StockReceipt, Supplier, User
from app.schemas.stock import CreateReceiptRequest

# --- Quantities --------------------------------------------------------------


def quantity_on_hand(db: Session, pharmacy_id: uuid.UUID, product_id: uuid.UUID) -> int:
    """How many units of one product the pharmacy has, across all its batches."""
    total = db.scalar(
        select(func.coalesce(func.sum(StockMovement.quantity), 0)).where(
            StockMovement.pharmacy_id == pharmacy_id, StockMovement.product_id == product_id
        )
    )
    return int(total)


def quantities_on_hand(db: Session, pharmacy_id: uuid.UUID, product_ids: Iterable[uuid.UUID]) -> dict[uuid.UUID, int]:
    """Quantity on hand for many products, in ONE query (not one per product).

    Every product asked about is in the result; one with no movements has 0.
    """
    return {product_id: level.on_hand for product_id, level in stock_levels(db, pharmacy_id, product_ids).items()}


# --- Sellable stock ---------------------------------------------------------------
# A batch is sellable when it has stock left and hasn't reached its expiry
# date: no expiry date, or one AFTER today in the pharmacies' time zone. A
# batch can't be sold on its expiry date. The rule is written twice, once for
# SQL and once for Python, and tests/test_sales.py checks they agree.


def sellable_expiry(today: date) -> ColumnElement[bool]:
    """SQL: the batch's expiry date still allows it to be sold today."""
    return or_(Batch.expiry_date.is_(None), Batch.expiry_date > today)


def is_sellable(expiry_date: date | None, quantity_left: int, today: date) -> bool:
    return quantity_left > 0 and (expiry_date is None or expiry_date > today)


@dataclass(frozen=True)
class StockLevel:
    on_hand: int  # everything on the shelf, expired included
    sellable: int  # only what may be sold today


def stock_levels(db: Session, pharmacy_id: uuid.UUID, product_ids: Iterable[uuid.UUID]) -> dict[uuid.UUID, StockLevel]:
    """Quantity on hand and quantity sellable for many products, in ONE query.

    Every product asked about is in the result; one with no movements has 0 of both.
    """
    wanted = set(product_ids)
    if not wanted:
        return {}
    today = pharmacy_today()
    # Step 1 (the inner query): what is left in each batch
    per_batch = (
        select(
            StockMovement.product_id,
            func.sum(StockMovement.quantity).label("left"),
            sellable_expiry(today).label("in_date"),
        )
        .join(Batch, Batch.id == StockMovement.batch_id)
        .where(StockMovement.pharmacy_id == pharmacy_id, StockMovement.product_id.in_(wanted))
        .group_by(StockMovement.product_id, Batch.id)
        .subquery()
    )
    # Step 2: add the batches up per product. FILTER adds only the rows that
    # match, so the sellable total skips expired and empty batches.
    sellable = func.sum(per_batch.c.left).filter(and_(per_batch.c.in_date, per_batch.c.left > 0))
    rows = db.execute(
        select(per_batch.c.product_id, func.sum(per_batch.c.left), func.coalesce(sellable, 0)).group_by(
            per_batch.c.product_id
        )
    ).all()
    found = {product_id: StockLevel(int(on_hand), int(sellable)) for product_id, on_hand, sellable in rows}
    return {product_id: found.get(product_id, StockLevel(0, 0)) for product_id in wanted}


# First expired, first out: soonest expiry first, batches that don't expire
# last, then the oldest received, then id so the order is always the same. The
# one definition of this order: whatever sells stock must take from batches in it.
FEFO_ORDER = (Batch.expiry_date.asc().nulls_last(), StockReceipt.received_at.asc(), Batch.id.asc())


def batches_query(
    pharmacy_id: uuid.UUID,
    product_ids: Iterable[uuid.UUID],
    *,
    in_stock_only: bool = False,
    sellable_on: date | None = None,
) -> Select:
    """Batches of these products as (Batch, received_at, quantity_left) rows
    (no order: the caller sorts, normally by FEFO_ORDER).

    in_stock_only leaves out batches with nothing left. sellable_on leaves out
    everything that can't be sold on that date: empty, expired, or expiring
    that day.
    """
    left = func.coalesce(func.sum(StockMovement.quantity), 0)
    query = (
        select(Batch, StockReceipt.received_at, left.label("quantity_left"))
        .join(StockReceipt, StockReceipt.id == Batch.receipt_id)
        .outerjoin(StockMovement, StockMovement.batch_id == Batch.id)
        .where(Batch.pharmacy_id == pharmacy_id, Batch.product_id.in_(set(product_ids)))
        .group_by(Batch.id, StockReceipt.id)
    )
    if sellable_on is not None:
        query = query.where(sellable_expiry(sellable_on))
    # HAVING filters on the total, after the movements are added up (WHERE runs before)
    if in_stock_only or sellable_on is not None:
        query = query.having(left > 0)
    return query


def product_batches_query(pharmacy_id: uuid.UUID, product_id: uuid.UUID, *, in_stock_only: bool = False) -> Select:
    """One product's batches: see batches_query."""
    return batches_query(pharmacy_id, [product_id], in_stock_only=in_stock_only)


@dataclass(frozen=True)
class BatchQuantity:
    batch_id: uuid.UUID
    batch_number: str
    expiry_date: date | None
    quantity: int


def batch_quantities(
    db: Session, pharmacy_id: uuid.UUID, product_id: uuid.UUID, *, in_stock_only: bool = False
) -> list[BatchQuantity]:
    """How many units are left in each batch of a product, in FEFO_ORDER. One query."""
    query = product_batches_query(pharmacy_id, product_id, in_stock_only=in_stock_only)
    return [
        BatchQuantity(batch.id, batch.batch_number, batch.expiry_date, int(left))
        for batch, _, left in db.execute(query.order_by(*FEFO_ORDER)).all()
    ]


def batch_details(rows: Iterable, *, include_cost: bool) -> list[dict[str, Any]]:
    """product_batches_query rows as response items. Without include_cost the
    unit cost is never put in the item, so there is nothing to leak."""
    today = pharmacy_today()
    items = []
    for batch, received_at, left in rows:
        item = {
            "id": batch.id,
            "batch_number": batch.batch_number,
            "expiry_date": batch.expiry_date,
            "days_until_expiry": (batch.expiry_date - today).days if batch.expiry_date else None,
            "quantity_left": int(left),
            "received_at": received_at,
            "receipt_id": batch.receipt_id,
            "sellable": is_sellable(batch.expiry_date, int(left), today),
        }
        if include_cost:
            item["unit_cost_kobo"] = batch.unit_cost_kobo
        items.append(item)
    return items


# --- The ledger -------------------------------------------------------------------------


def movements_query(
    pharmacy_id: uuid.UUID,
    *,
    product_id: uuid.UUID | None = None,
    batch_id: uuid.UUID | None = None,
    movement_type: MovementType | None = None,
    from_date: date | None = None,
    to_date: date | None = None,
) -> Select:
    """The pharmacy's ledger as (StockMovement, product name, batch number,
    user's name) rows matching the filters (no order: the caller sorts).

    The names come from joins in this one query, not a query per row. The
    pharmacy filter always applies, so another pharmacy's product_id or
    batch_id simply matches nothing.
    """
    query = (
        select(StockMovement, Product.name, Batch.batch_number, User.full_name)
        .join(Product, Product.id == StockMovement.product_id)
        .join(Batch, Batch.id == StockMovement.batch_id)
        .join(User, User.id == StockMovement.created_by)
        .where(StockMovement.pharmacy_id == pharmacy_id)
    )
    if product_id is not None:
        query = query.where(StockMovement.product_id == product_id)
    if batch_id is not None:
        query = query.where(StockMovement.batch_id == batch_id)
    if movement_type is not None:
        query = query.where(StockMovement.movement_type == movement_type)
    return in_date_range(query, StockMovement.created_at, from_date, to_date)


def movement_details(rows: Iterable) -> list[dict[str, Any]]:
    """movements_query rows as response items."""
    return [
        {
            "id": movement.id,
            "product_id": movement.product_id,
            "product_name": product_name,
            "batch_id": movement.batch_id,
            "batch_number": batch_number,
            "movement_type": movement.movement_type,
            "quantity": movement.quantity,
            "reason": movement.reason,
            "receipt_id": movement.receipt_id,
            "created_by": {"id": movement.created_by, "full_name": user_name},
            "created_at": movement.created_at,
        }
        for movement, product_name, batch_number, user_name in rows
    ]


# --- Dates in the pharmacies' time zone ---------------------------------------------------


def pharmacy_today(now: datetime | None = None) -> date:
    """Today's date where the pharmacies are (PHARMACY_TIMEZONE), not on the server."""
    return (now or datetime.now(UTC)).astimezone(settings.pharmacy_zone).date()


def in_date_range(query: Select, column: InstrumentedAttribute, first: date | None, last: date | None) -> Select:
    """Only rows whose time falls on a calendar date from first to last, both
    inclusive, in the pharmacies' time zone: last 2026-12-16 includes
    everything that day, up to midnight in Lagos. None means no limit."""
    if first is not None:
        query = query.where(column >= datetime.combine(first, time.min, tzinfo=settings.pharmacy_zone))
    # Nothing is later than the last date Python has, and it has no next day
    if last is not None and last < date.max:
        next_day = last + timedelta(days=1)
        query = query.where(column < datetime.combine(next_day, time.min, tzinfo=settings.pharmacy_zone))
    return query


# --- Receiving stock -----------------------------------------------------------


def _check_receipt(db: Session, pharmacy_id: uuid.UUID, body: CreateReceiptRequest, now: datetime) -> dict:
    """Every rule that needs the database or today's date. Collects all the
    problems and raises them together as one 422, or returns the products."""
    problems: list[tuple[tuple[str | int, ...], str]] = []
    today = pharmacy_today(now)

    received_at = body.received_at or now
    if received_at > now:
        problems.append((("received_at",), "received_at can't be in the future"))
    received_date = received_at.astimezone(settings.pharmacy_zone).date()

    if body.supplier_id is not None:
        # Filtered by pharmacy: another pharmacy's supplier is simply "not found"
        supplier = db.scalar(
            select(Supplier).where(Supplier.id == body.supplier_id, Supplier.pharmacy_id == pharmacy_id)
        )
        if supplier is None:
            problems.append((("supplier_id",), "Supplier not found"))
        elif not supplier.is_active:
            problems.append((("supplier_id",), "This supplier is archived; restore it before receiving from it"))

    # Every product on the receipt in ONE query, however many lines there are
    product_ids = {line.product_id for line in body.lines}
    products = {
        product.id: product
        for product in db.scalars(
            select(Product).where(Product.pharmacy_id == pharmacy_id, Product.id.in_(product_ids))
        )
    }

    # Stock must expire after today and after the day it was received
    must_expire_after = max(today, received_date)
    seen: dict[tuple, int] = {}
    for position, line in enumerate(body.lines):
        product = products.get(line.product_id)
        if product is None:
            problems.append((("lines", position, "product_id"), "Product not found"))
        elif not product.is_active:
            problems.append(
                (("lines", position, "product_id"), "This product is archived; restore it before receiving stock")
            )

        if line.expiry_date is not None and line.expiry_date <= must_expire_after:
            if line.expiry_date <= today:
                message = f"This batch has already expired or expires today: stock must expire after {today}"
            else:
                message = f"The expiry date must be after the received date ({received_date})"
            problems.append((("lines", position, "expiry_date"), message))

        # Batch numbers are compared ignoring case: "pa2611" is the same batch as "PA2611"
        key = (line.product_id, line.batch_number.casefold(), line.expiry_date)
        if key in seen:
            problems.append(
                (
                    ("lines", position, "batch_number"),
                    f"Same product, batch number and expiry date as lines[{seen[key]}]: combine them into one line",
                )
            )
        else:
            seen[key] = position

    if problems:
        raise invalid_body(problems)
    return products


def create_receipt(db: Session, user: User, body: CreateReceiptRequest) -> dict[str, Any]:
    """Save a delivery: the receipt, one batch per line and one "received"
    movement per line, all in ONE transaction. If anything fails, nothing is
    saved. Returns the receipt as load_receipt does."""
    now = datetime.now(UTC)
    _check_receipt(db, user.pharmacy_id, body, now)

    # Ids are made here, so every row can point at the others before anything
    # is written, and everything goes in one commit
    receipt = StockReceipt(
        id=uuid.uuid4(),
        pharmacy_id=user.pharmacy_id,
        supplier_id=body.supplier_id,
        reference=body.reference,
        received_at=body.received_at or now,
        received_by=user.id,
        notes=body.notes,
    )
    batches = []
    movements = []
    for line_number, line in enumerate(body.lines, start=1):
        batch = Batch(
            id=uuid.uuid4(),
            pharmacy_id=user.pharmacy_id,
            product_id=line.product_id,
            receipt_id=receipt.id,
            line_number=line_number,
            batch_number=line.batch_number,
            expiry_date=line.expiry_date,
            unit_cost_kobo=line.unit_cost_kobo,
        )
        batches.append(batch)
        movements.append(
            StockMovement(
                pharmacy_id=user.pharmacy_id,
                product_id=line.product_id,
                batch_id=batch.id,
                movement_type=MovementType.RECEIVED,
                quantity=line.quantity,
                receipt_id=receipt.id,
                created_by=user.id,
            )
        )

    try:
        # Written in this order because each step's foreign keys point at the
        # one before. flush() sends the rows to the database but doesn't save
        # them: only the single commit() at the end does. (SQLAlchemy orders
        # inserts by relationship()s between models, and these have none.)
        for rows in ([receipt], batches, movements):
            db.add_all(rows)
            db.flush()
        db.commit()
    except Exception:
        db.rollback()
        raise
    return load_receipt(db, user.pharmacy_id, receipt.id)


def _receipt_header_query(pharmacy_id: uuid.UUID) -> Select:
    """A pharmacy's receipts with their supplier's name and receiver's name."""
    return (
        select(StockReceipt, Supplier.name, User.full_name)
        .outerjoin(Supplier, Supplier.id == StockReceipt.supplier_id)
        .join(User, User.id == StockReceipt.received_by)
        .where(StockReceipt.pharmacy_id == pharmacy_id)
    )


def _header(receipt: StockReceipt, supplier_name: str | None, receiver_name: str) -> dict[str, Any]:
    return {
        "id": receipt.id,
        "supplier": {"id": receipt.supplier_id, "name": supplier_name} if receipt.supplier_id else None,
        "reference": receipt.reference,
        "received_at": receipt.received_at,
        "received_by": {"id": receipt.received_by, "full_name": receiver_name},
    }


def load_receipt(db: Session, pharmacy_id: uuid.UUID, receipt_id: uuid.UUID) -> dict[str, Any] | None:
    """One receipt with its lines, or None if it isn't in this pharmacy. Two queries."""
    row = db.execute(_receipt_header_query(pharmacy_id).where(StockReceipt.id == receipt_id)).first()
    if row is None:
        return None
    receipt, supplier_name, receiver_name = row

    lines = db.execute(
        select(Batch, Product.name, Product.barcode, Product.unit, StockMovement.quantity)
        .join(Product, Product.id == Batch.product_id)
        # The movement that received this batch on this receipt
        .join(
            StockMovement,
            and_(
                StockMovement.batch_id == Batch.id,
                StockMovement.receipt_id == Batch.receipt_id,
                StockMovement.movement_type == MovementType.RECEIVED,
            ),
        )
        .where(Batch.pharmacy_id == pharmacy_id, Batch.receipt_id == receipt.id)
        .order_by(Batch.line_number)
    ).all()

    line_items = [
        {
            "batch_id": batch.id,
            "product_id": batch.product_id,
            "product_name": name,
            "barcode": barcode,
            "unit": unit,
            "batch_number": batch.batch_number,
            "expiry_date": batch.expiry_date,
            "quantity": quantity,
            "unit_cost_kobo": batch.unit_cost_kobo,
            # Python ints don't overflow, so a big line total is always right
            "line_total_kobo": quantity * batch.unit_cost_kobo,
        }
        for batch, name, barcode, unit, quantity in lines
    ]
    return _header(receipt, supplier_name, receiver_name) | {
        "notes": receipt.notes,
        "created_at": receipt.created_at,
        "lines": line_items,
        "total_cost_kobo": sum(item["line_total_kobo"] for item in line_items),
    }


def receipts_query(
    pharmacy_id: uuid.UUID,
    *,
    supplier_id: uuid.UUID | None = None,
    received_from: date | None = None,
    received_to: date | None = None,
) -> Select:
    """The pharmacy's receipts matching the filters (no order: the caller sorts).
    The date range is inclusive, in the pharmacies' time zone (see in_date_range)."""
    query = _receipt_header_query(pharmacy_id)
    if supplier_id is not None:
        query = query.where(StockReceipt.supplier_id == supplier_id)
    return in_date_range(query, StockReceipt.received_at, received_from, received_to)


def receipt_summaries(db: Session, page_rows: list) -> list[dict[str, Any]]:
    """Line count and total cost for a page of receipts, in ONE query."""
    receipt_ids = [row[0].id for row in page_rows]
    totals: dict[uuid.UUID, tuple[int, int]] = {}
    if receipt_ids:
        # quantity x cost as BIGINT: as integers, 1,000,000 units at a high cost
        # would overflow PostgreSQL's 32-bit integer
        line_total = cast(StockMovement.quantity, BigInteger) * Batch.unit_cost_kobo
        for receipt_id, line_count, total in db.execute(
            select(Batch.receipt_id, func.count(Batch.id), func.sum(line_total))
            .join(
                StockMovement,
                and_(
                    StockMovement.batch_id == Batch.id,
                    StockMovement.receipt_id == Batch.receipt_id,
                    StockMovement.movement_type == MovementType.RECEIVED,
                ),
            )
            .where(Batch.receipt_id.in_(receipt_ids))
            .group_by(Batch.receipt_id)
        ):
            totals[receipt_id] = (line_count, int(total))
    return [
        _header(receipt, supplier_name, receiver_name)
        | {"line_count": totals.get(receipt.id, (0, 0))[0], "total_cost_kobo": totals.get(receipt.id, (0, 0))[1]}
        for receipt, supplier_name, receiver_name in page_rows
    ]
