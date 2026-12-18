"""Returns: goods a customer brings back from a sale.

Every function takes the pharmacy and the user from the caller (the logged
in user), never from the request.

A return locks its SALE row first (SELECT ... FOR UPDATE), then reads how
much has already come back. Two returns of the same sale then happen one
after the other, and the second sees what the first returned, so together
they can never return more than was sold. A return only ADDS stock, so it
needs no product locks (see the rule at the top of app/services/sales.py).
Like selling, this depends on READ COMMITTED: see that docstring.
"""

import uuid
from collections import defaultdict
from datetime import date
from typing import Any

from sqlalchemy import Select, func, select, union_all
from sqlalchemy.orm import Session

from app.core.errors import NotFound, invalid_body
from app.models import (
    Batch,
    MovementType,
    Product,
    ReturnLine,
    Sale,
    SaleLine,
    SaleReturn,
    StockMovement,
    StockReceipt,
    User,
)
from app.schemas.returns import CreateReturnRequest
from app.services import stock
from app.services.sales import BatchRoom, allocate, returned_quantities

SALE_NOT_FOUND = "Sale not found"

# FEFO_ORDER backwards: the batch a sale took from LAST comes first. Stock
# goes back into batches in this order.
LAST_TAKEN_FIRST = (Batch.expiry_date.desc().nulls_first(), StockReceipt.received_at.desc(), Batch.id.desc())


def _lock_sale(db: Session, pharmacy_id: uuid.UUID, sale_id: uuid.UUID) -> Sale | None:
    """Load the sale and lock its row until the transaction ends. Another
    pharmacy's sale isn't found at all, exactly like one that doesn't exist.
    (A lock writes nothing, so the sales table's no-UPDATE trigger doesn't fire.)"""
    return db.scalar(select(Sale).where(Sale.id == sale_id, Sale.pharmacy_id == pharmacy_id).with_for_update())


def _check_return(
    body: CreateReturnRequest, sale_lines: dict[uuid.UUID, SaleLine], returned: dict[uuid.UUID, int]
) -> None:
    """Every rule about the lines. Collects all the problems and raises them
    together as one 422."""
    problems: list[tuple[tuple[str | int, ...], str]] = []
    first_line: dict[uuid.UUID, int] = {}
    for position, line in enumerate(body.lines):
        if line.sale_line_id in first_line:
            problems.append(
                (
                    ("lines", position, "sale_line_id"),
                    f"This sale line is already on lines[{first_line[line.sale_line_id]}]: "
                    "send it as one line with the total quantity",
                )
            )
            continue
        first_line[line.sale_line_id] = position

        sale_line = sale_lines.get(line.sale_line_id)
        if sale_line is None:
            # Includes another sale's line, and another pharmacy's
            problems.append((("lines", position, "sale_line_id"), "This line isn't part of this sale"))
            continue
        already = returned.get(sale_line.id, 0)
        returnable = sale_line.quantity - already
        if line.quantity > returnable:
            problems.append(
                (
                    ("lines", position, "quantity"),
                    f"Only {returnable} can still be returned: {sale_line.quantity} sold, {already} already returned",
                )
            )
    if problems:
        raise invalid_body(problems)


def _still_out(db: Session, pharmacy_id: uuid.UUID, sale_line_ids: set[uuid.UUID]) -> dict[uuid.UUID, list[BatchRoom]]:
    """For each sale line, the batches its stock came from and how much of
    that is still out (sold from the batch, minus what has gone back to it),
    last taken first. ONE query for all the lines.

    The sale's movements and the returns' movements are put together (UNION
    ALL), then added up per sale line and batch: sold movements are
    negative and returned ones positive, so minus the sum is what's still out.
    """
    sold = select(
        StockMovement.sale_line_id.label("sale_line_id"), StockMovement.batch_id, StockMovement.quantity
    ).where(StockMovement.pharmacy_id == pharmacy_id, StockMovement.sale_line_id.in_(sale_line_ids))
    returned = (
        select(ReturnLine.sale_line_id, StockMovement.batch_id, StockMovement.quantity)
        .join(ReturnLine, ReturnLine.id == StockMovement.return_line_id)
        .where(StockMovement.pharmacy_id == pharmacy_id, ReturnLine.sale_line_id.in_(sale_line_ids))
    )
    moves = union_all(sold, returned).subquery()
    out = -func.sum(moves.c.quantity)
    rows = db.execute(
        select(moves.c.sale_line_id, Batch.id, out)
        .join(Batch, Batch.id == moves.c.batch_id)
        .join(StockReceipt, StockReceipt.id == Batch.receipt_id)
        .group_by(moves.c.sale_line_id, Batch.id, StockReceipt.id)
        .having(out > 0)
        .order_by(*LAST_TAKEN_FIRST)
    ).all()
    batches: dict[uuid.UUID, list[BatchRoom]] = defaultdict(list)
    for sale_line_id, batch_id, quantity in rows:
        batches[sale_line_id].append(BatchRoom(batch_id, int(quantity)))
    return batches


def create_return(db: Session, user: User, sale_id: uuid.UUID, body: CreateReturnRequest) -> dict[str, Any]:
    """Process a return, in the caller's transaction:

    1. Lock the sale's row (404 if it isn't this pharmacy's).
    2. Read the sale's lines and how much of each has already come back.
       Any other return of this sale is waiting for the lock, so this can't change.
    3. Check the lines; any problem is a 422 listing every one.
    4. Work out which batches each line's stock goes back into: those its
       sale line took from, the last one taken first, never more into a batch
       than is still out from it. Expired batches take their stock back too.
    5. Save the return, its lines (refund = quantity x the price paid) and
       one returned movement per batch.

    Doesn't commit: the caller does (through run_once, after storing the
    response with its Idempotency-Key), which also releases the lock.
    Returns the return as load_return does.
    """
    sale = _lock_sale(db, user.pharmacy_id, sale_id)
    if sale is None:
        raise NotFound(SALE_NOT_FOUND)

    sale_lines = {
        line.id: line
        for line in db.scalars(
            select(SaleLine).where(SaleLine.pharmacy_id == user.pharmacy_id, SaleLine.sale_id == sale.id)
        )
    }
    returned = returned_quantities(db, user.pharmacy_id, sale_lines)
    _check_return(body, sale_lines, returned)

    batches = _still_out(db, user.pharmacy_id, {line.sale_line_id for line in body.lines})

    sale_return = SaleReturn(
        id=uuid.uuid4(),
        pharmacy_id=user.pharmacy_id,
        sale_id=sale.id,
        processed_by=user.id,
        reason=body.reason,
        refund_total_kobo=0,
    )
    lines = []
    movements = []
    for line_number, line in enumerate(body.lines, start=1):
        sale_line = sale_lines[line.sale_line_id]
        return_line = ReturnLine(
            id=uuid.uuid4(),
            pharmacy_id=user.pharmacy_id,
            return_id=sale_return.id,
            sale_id=sale.id,
            line_number=line_number,
            sale_line_id=sale_line.id,
            product_id=sale_line.product_id,
            quantity=line.quantity,
            # The price the customer paid, from the sale line, not today's price
            refund_kobo=line.quantity * sale_line.unit_price_kobo,
        )
        lines.append(return_line)
        # Can't come up short: what's still out across the batches always adds
        # up to what's still returnable, and step 3 checked against that
        put_back = allocate(line.quantity, batches[sale_line.id])
        assert put_back is not None, "returnable stock and batches disagree"
        movements += [
            StockMovement(
                pharmacy_id=user.pharmacy_id,
                product_id=sale_line.product_id,
                batch_id=batch_id,
                movement_type=MovementType.RETURNED,
                quantity=quantity,
                return_line_id=return_line.id,
                created_by=user.id,
            )
            for batch_id, quantity in put_back
        ]
    sale_return.refund_total_kobo = sum(return_line.refund_kobo for return_line in lines)

    # In this order because each step's foreign keys point at the one before.
    # Each step is one INSERT however many rows (see the Batch model).
    for rows in ([sale_return], lines, movements):
        db.add_all(rows)
        db.flush()
    return load_return(db, user.pharmacy_id, sale_return.id)


# --- Reading returns ------------------------------------------------------------------


def _returns(pharmacy_id: uuid.UUID) -> Select:
    """A pharmacy's returns, with the name of the user who processed each."""
    return (
        select(SaleReturn, User.full_name)
        .join(User, User.id == SaleReturn.processed_by)
        .where(SaleReturn.pharmacy_id == pharmacy_id)
    )


def _header(sale_return: SaleReturn, processed_by_name: str) -> dict[str, Any]:
    return {
        "id": sale_return.id,
        "sale_id": sale_return.sale_id,
        "processed_by": {"id": sale_return.processed_by, "full_name": processed_by_name},
        "returned_at": sale_return.returned_at,
        "reason": sale_return.reason,
        "refund_total_kobo": sale_return.refund_total_kobo,
    }


def load_return(db: Session, pharmacy_id: uuid.UUID, return_id: uuid.UUID) -> dict[str, Any] | None:
    """One return with its lines and the batches each line's stock went back
    into, or None if it isn't this pharmacy's. Three queries, however many lines."""
    row = db.execute(_returns(pharmacy_id).where(SaleReturn.id == return_id)).first()
    if row is None:
        return None
    sale_return, processed_by_name = row

    lines = db.execute(
        select(ReturnLine, SaleLine.unit_price_kobo, Product.name, Product.barcode, Product.unit)
        .join(SaleLine, SaleLine.id == ReturnLine.sale_line_id)
        .join(Product, Product.id == ReturnLine.product_id)
        .where(ReturnLine.pharmacy_id == pharmacy_id, ReturnLine.return_id == sale_return.id)
        .order_by(ReturnLine.line_number)
    ).all()

    # Every line's batches at once, in the order the stock went back
    put_back: dict[uuid.UUID, list[dict[str, Any]]] = {line.id: [] for line, *_ in lines}
    for movement, batch in db.execute(
        select(StockMovement, Batch)
        .join(Batch, Batch.id == StockMovement.batch_id)
        .join(StockReceipt, StockReceipt.id == Batch.receipt_id)
        .where(StockMovement.pharmacy_id == pharmacy_id, StockMovement.return_line_id.in_(put_back))
        .order_by(*LAST_TAKEN_FIRST)
    ).all():
        put_back[movement.return_line_id].append(
            {
                "batch_id": batch.id,
                "batch_number": batch.batch_number,
                "expiry_date": batch.expiry_date,
                "quantity": movement.quantity,
            }
        )

    return _header(sale_return, processed_by_name) | {
        "lines": [
            {
                "sale_line_id": line.sale_line_id,
                "product_id": line.product_id,
                "product_name": name,
                "barcode": barcode,
                "unit": unit,
                "quantity": line.quantity,
                "unit_price_kobo": unit_price,
                "refund_kobo": line.refund_kobo,
                "batches": put_back[line.id],
            }
            for line, unit_price, name, barcode, unit in lines
        ]
    }


def returns_query(
    pharmacy_id: uuid.UUID,
    *,
    sale_id: uuid.UUID | None = None,
    from_date: date | None = None,
    to_date: date | None = None,
) -> Select:
    """A pharmacy's returns matching the filters (no order: the caller
    sorts). Dates are whole days in the pharmacies' time zone."""
    query = _returns(pharmacy_id)
    if sale_id is not None:
        query = query.where(SaleReturn.sale_id == sale_id)
    return stock.in_date_range(query, SaleReturn.returned_at, from_date, to_date)


def return_summaries(db: Session, page_rows: list) -> list[dict[str, Any]]:
    """The page's returns with each one's line count, in ONE extra query."""
    return_ids = [row[0].id for row in page_rows]
    counts: dict[uuid.UUID, int] = {}
    if return_ids:
        counts = dict(
            db.execute(
                select(ReturnLine.return_id, func.count(ReturnLine.id))
                .where(ReturnLine.return_id.in_(return_ids))
                .group_by(ReturnLine.return_id)
            ).all()
        )
    return [
        _header(sale_return, processed_by_name) | {"line_count": counts.get(sale_return.id, 0)}
        for sale_return, processed_by_name in page_rows
    ]
