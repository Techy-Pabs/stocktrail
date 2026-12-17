"""Selling: /api/v1/sales.

Everyone in the pharmacy can sell. Owners and managers see every sale; staff
see only the sales they made, and get the same 404 for anyone else's as for
a sale that doesn't exist (or is another pharmacy's). There is no PATCH or
DELETE: sales can't be changed.
"""

import uuid
from datetime import date
from typing import Annotated

from fastapi import APIRouter, Depends, Path, Query, status

from app.core.errors import ErrorResponse, NotFound
from app.core.paging import Page, Pagination, count, sort_param
from app.dependencies import CurrentUser, DbSession
from app.docs import examples
from app.models import PaymentMethod, Sale
from app.routers.stock import check_date_order
from app.schemas.sales import CreateSaleRequest, SaleResponse, SaleSummary
from app.services import sales as service

router = APIRouter(
    prefix="/sales",
    tags=["sales"],
    responses={
        401: examples.response(
            "Not logged in", examples.error("not_authenticated", "Could not validate credentials"), ErrorResponse
        )
    },
)

SALE_NOT_FOUND = "Sale not found"

SaleSort = sort_param({"sold_at": Sale.sold_at}, default="-sold_at", tie_breaker=Sale.id)


@router.post(
    "",
    response_model=SaleResponse,
    status_code=status.HTTP_201_CREATED,
    responses={
        201: examples.response("The sale, with the batches each line was taken from", examples.SALE),
        409: examples.response(
            "Not enough sellable stock for one or more lines. Nothing was sold.",
            examples.INSUFFICIENT_STOCK,
            ErrorResponse,
        ),
        422: examples.response(
            "Invalid request. Each problem names its field, e.g. lines[2].product_id (counted from 0)",
            examples.SALE_LINE_ERROR,
            ErrorResponse,
        ),
    },
)
def create_sale(body: CreateSaleRequest, current_user: CurrentUser, db: DbSession):
    """Sell one or more products. Each line's stock is taken from the batches
    that expire soonest (first expired, first out), skipping expired batches
    and any expiring today. The price is each product's current selling price.

    Everything is saved together or not at all: if any line is short of
    sellable stock, the 409 lists every short line and nothing is sold.
    """
    return service.create_sale(db, current_user, body)


@router.get(
    "",
    response_model=Page[SaleSummary],
    responses={200: examples.response("A page of sales, newest first", examples.SALE_PAGE)},
)
def list_sales(
    current_user: CurrentUser,
    db: DbSession,
    page: Pagination = Depends(),
    order_by: list = Depends(SaleSort),
    customer_id: uuid.UUID | None = Query(None, description="Only sales to this customer"),
    sold_by: uuid.UUID | None = Query(None, description="Only sales by this user"),
    payment_method: PaymentMethod | None = Query(None, description="Only sales paid this way"),
    from_date: date | None = Query(None, description="Sold on or after this date (Lagos time)"),
    to_date: date | None = Query(None, description="Sold on or before this date (Lagos time)"),
):
    """Sales, newest first, with each one's total and line count. Owners and
    managers see every sale in the pharmacy; staff see only their own."""
    check_date_order("from_date", from_date, "to_date", to_date)
    query = service.sales_query(
        current_user,
        customer_id=customer_id,
        sold_by=sold_by,
        payment_method=payment_method,
        from_date=from_date,
        to_date=to_date,
    )
    rows = db.execute(query.order_by(*order_by).limit(page.limit).offset(page.offset)).all()
    return Page(items=service.sale_summaries(db, rows), total=count(db, query), limit=page.limit, offset=page.offset)


@router.get(
    "/{sale_id}",
    response_model=SaleResponse,
    responses={
        200: examples.response("The sale and its lines", examples.SALE),
        404: examples.response(
            "No such sale that you can see", examples.error("not_found", SALE_NOT_FOUND), ErrorResponse
        ),
    },
)
def get_sale(
    sale_id: Annotated[uuid.UUID, Path(description="The sale's id", examples=[examples.SALE_ID])],
    current_user: CurrentUser,
    db: DbSession,
):
    """One sale with its lines and the batches each line was taken from.
    Staff can only open their own sales."""
    sale = service.load_sale(db, current_user, sale_id)
    if sale is None:
        raise NotFound(SALE_NOT_FOUND)
    return sale
