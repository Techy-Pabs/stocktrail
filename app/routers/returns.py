"""Returns: POST /api/v1/sales/{sale_id}/returns and /api/v1/returns.

Owners and managers only, on every route: a return hands money back, so
staff can't make one (403). A sale or return from another pharmacy gets the
same 404 as one that doesn't exist. There is no PATCH or DELETE: returns
can't be changed.
"""

import uuid
from datetime import date
from typing import Annotated

from fastapi import APIRouter, Depends, Path, Query, status

from app.core import idempotency
from app.core.errors import ErrorResponse, NotFound
from app.core.paging import Page, Pagination, count, sort_param
from app.dependencies import DbSession, OwnerOrManager, require_owner_or_manager
from app.docs import examples
from app.models import SaleReturn
from app.routers.stock import check_date_order
from app.schemas.returns import CreateReturnRequest, ReturnResponse, ReturnSummary
from app.services import returns as service

# The router-level dependency guards every route here, including any added
# later: staff get 403 before a route even runs
router = APIRouter(
    tags=["returns"],
    dependencies=[Depends(require_owner_or_manager)],
    responses={
        401: examples.response(
            "Not logged in", examples.error("not_authenticated", "Could not validate credentials"), ErrorResponse
        ),
        403: examples.response(
            "Only owners and managers can process and see returns",
            examples.error("forbidden", "You don't have permission to do this"),
            ErrorResponse,
        ),
    },
)

RETURN_NOT_FOUND = "Return not found"

ReturnSort = sort_param({"returned_at": SaleReturn.returned_at}, default="-returned_at", tie_breaker=SaleReturn.id)


@router.post(
    "/sales/{sale_id}/returns",
    response_model=ReturnResponse,
    status_code=status.HTTP_201_CREATED,
    openapi_extra=idempotency.OPENAPI_EXTRA,
    responses={
        201: examples.replayable("The return, with the batches each line's stock went back into", examples.RETURN),
        400: examples.response("The Idempotency-Key header is missing or invalid", examples.KEY_MISSING, ErrorResponse),
        404: examples.response(
            "No such sale in your pharmacy", examples.error("not_found", service.SALE_NOT_FOUND), ErrorResponse
        ),
        422: examples.responses(
            "Invalid request, or an Idempotency-Key already used for a different request",
            {
                "too_many": ("More than can still be returned, and a line from another sale", examples.RETURN_ERROR),
                "key_reused": ("The key was used before for a different request", examples.KEY_REUSED),
            },
            ErrorResponse,
        ),
    },
)
def create_return(
    sale_id: Annotated[uuid.UUID, Path(description="The sale the goods came from", examples=[examples.SALE_ID])],
    body: CreateReturnRequest,
    user: OwnerOrManager,
    db: DbSession,
    idempotency_key: idempotency.IdempotencyKey,
):
    """Take back goods from a sale and refund them. Each line names a line of
    the sale (its `id` in the sale's `lines`) and how many came back, up to
    what was sold minus what has already been returned (`quantity_returned`).

    The refund is the quantity times the price paid, from the sale, even if
    the product's price has changed since. The stock goes back into the
    batches the sale took it from, the last one taken first, expired ones
    included: expired stock adds to `quantity_on_hand` but not to
    `quantity_sellable`. Damaged goods still go back into stock for now: they
    will be written off once write-offs exist.

    Everything is saved together or not at all: any problem is a 422 listing
    every problem, and nothing is returned.

    **Idempotency-Key** (required): generate a new UUID for each new return,
    and send the same one again only to retry that return. A retry of a
    return that went through gets the same return back (with
    `Idempotent-Replayed: true`) and nothing is refunded twice.
    """
    return idempotency.run_once(
        db,
        user,
        idempotency_key,
        body=body,
        path={"sale_id": sale_id},
        work=lambda: service.create_return(db, user, sale_id, body),
        response_model=ReturnResponse,
    )


@router.get(
    "/returns",
    response_model=Page[ReturnSummary],
    responses={200: examples.response("A page of returns, newest first", examples.RETURN_PAGE)},
)
def list_returns(
    user: OwnerOrManager,
    db: DbSession,
    page: Pagination = Depends(),
    order_by: list = Depends(ReturnSort),
    sale_id: uuid.UUID | None = Query(None, description="Only returns from this sale"),
    from_date: date | None = Query(None, description="Returned on or after this date (Lagos time)"),
    to_date: date | None = Query(None, description="Returned on or before this date (Lagos time)"),
):
    """The pharmacy's returns, newest first, with each one's refund total and line count."""
    check_date_order("from_date", from_date, "to_date", to_date)
    query = service.returns_query(user.pharmacy_id, sale_id=sale_id, from_date=from_date, to_date=to_date)
    rows = db.execute(query.order_by(*order_by).limit(page.limit).offset(page.offset)).all()
    return Page(items=service.return_summaries(db, rows), total=count(db, query), limit=page.limit, offset=page.offset)


@router.get(
    "/returns/{return_id}",
    response_model=ReturnResponse,
    responses={
        200: examples.response("The return and its lines", examples.RETURN),
        404: examples.response(
            "No such return in your pharmacy", examples.error("not_found", RETURN_NOT_FOUND), ErrorResponse
        ),
    },
)
def get_return(
    return_id: Annotated[uuid.UUID, Path(description="The return's id", examples=[examples.RETURN_ID])],
    user: OwnerOrManager,
    db: DbSession,
):
    """One return with its lines and the batches each line's stock went back into."""
    sale_return = service.load_return(db, user.pharmacy_id, return_id)
    if sale_return is None:
        raise NotFound(RETURN_NOT_FOUND)
    return sale_return
