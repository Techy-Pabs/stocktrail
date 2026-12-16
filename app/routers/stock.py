"""Receiving stock: /api/v1/stock/receipts.

Owners and managers only, on every route: receipts show what the pharmacy
paid (cost prices), which staff don't see. A receipt from another pharmacy
gets the same 404 as one that doesn't exist.
"""

import uuid
from datetime import date
from typing import Annotated

from fastapi import APIRouter, Depends, Path, Query, status
from fastapi.exceptions import RequestValidationError

from app.core.errors import ErrorResponse, NotFound
from app.core.paging import Page, Pagination, count, sort_param
from app.dependencies import DbSession, OwnerOrManager, require_owner_or_manager
from app.docs import examples
from app.models import StockReceipt
from app.schemas.stock import CreateReceiptRequest, ReceiptResponse, ReceiptSummary
from app.services import stock as service

# The router-level dependency guards every route here, including any added
# later: staff get 403 before a route even runs
router = APIRouter(
    prefix="/stock/receipts",
    tags=["stock"],
    dependencies=[Depends(require_owner_or_manager)],
    responses={
        401: examples.response(
            "Not logged in", examples.error("not_authenticated", "Could not validate credentials"), ErrorResponse
        ),
        403: examples.response(
            "Only owners and managers can see or record receipts (they show cost prices)",
            examples.error("forbidden", "You don't have permission to do this"),
            ErrorResponse,
        ),
    },
)

RECEIPT_NOT_FOUND = "Receipt not found"

ReceiptSort = sort_param({"received_at": StockReceipt.received_at}, default="-received_at", tie_breaker=StockReceipt.id)


@router.post(
    "",
    response_model=ReceiptResponse,
    status_code=status.HTTP_201_CREATED,
    responses={
        201: examples.response("The saved receipt, with a batch for each line", examples.RECEIPT),
        422: examples.response(
            "Invalid request. Each problem names its field, e.g. lines[2].product_id (counted from 0)",
            examples.RECEIPT_LINE_ERROR,
            ErrorResponse,
        ),
    },
)
def create_receipt(body: CreateReceiptRequest, user: OwnerOrManager, db: DbSession):
    """Receive a delivery. Each line becomes a new batch with its batch number,
    expiry date and unit cost, and its quantity is added to stock.

    Everything is saved together or not at all: if any line has a problem, the
    response lists every problem and nothing is saved. Products and the supplier
    must be active and in your pharmacy; stock that has already expired, or
    expires today, can't be received.
    """
    return service.create_receipt(db, user, body)


@router.get(
    "",
    response_model=Page[ReceiptSummary],
    responses={200: examples.response("A page of receipts, newest first", examples.RECEIPT_PAGE)},
)
def list_receipts(
    user: OwnerOrManager,
    db: DbSession,
    page: Pagination = Depends(),
    order_by: list = Depends(ReceiptSort),
    supplier_id: uuid.UUID | None = Query(None, description="Only receipts from this supplier"),
    received_from: date | None = Query(None, description="Received on or after this date (Lagos time)"),
    received_to: date | None = Query(None, description="Received on or before this date (Lagos time)"),
):
    """Your pharmacy's receipts, newest first, with each one's line count and total cost."""
    if received_from and received_to and received_from > received_to:
        raise RequestValidationError(
            [
                {
                    "type": "value_error",
                    "loc": ("query", "received_to"),
                    "msg": "received_to can't be before received_from",
                }
            ]
        )
    query = service.receipts_query(
        user.pharmacy_id, supplier_id=supplier_id, received_from=received_from, received_to=received_to
    )
    rows = db.execute(query.order_by(*order_by).limit(page.limit).offset(page.offset)).all()
    return Page(items=service.receipt_summaries(db, rows), total=count(db, query), limit=page.limit, offset=page.offset)


@router.get(
    "/{receipt_id}",
    response_model=ReceiptResponse,
    responses={
        200: examples.response("The receipt and its lines", examples.RECEIPT),
        404: examples.response(
            "No such receipt in your pharmacy", examples.error("not_found", RECEIPT_NOT_FOUND), ErrorResponse
        ),
    },
)
def get_receipt(
    receipt_id: Annotated[uuid.UUID, Path(description="The receipt's id", examples=[examples.RECEIPT_ID])],
    user: OwnerOrManager,
    db: DbSession,
):
    """One receipt with its lines, line totals and total cost."""
    receipt = service.load_receipt(db, user.pharmacy_id, receipt_id)
    if receipt is None:
        raise NotFound(RECEIPT_NOT_FOUND)
    return receipt
