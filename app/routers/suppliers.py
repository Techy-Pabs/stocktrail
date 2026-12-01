"""Suppliers: /api/v1/suppliers.

Everyone in the pharmacy can list and read suppliers; owners and managers can
add and change them. A supplier from another pharmacy gets the same 404 as
one that doesn't exist. There is no DELETE: suppliers are archived
(is_active=false), because deliveries will point at them.
"""

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, Path, Query, status

from app.core.errors import Conflict, ErrorResponse, NotFound
from app.core.paging import Page, Pagination, paginate, sort_param
from app.dependencies import CurrentUser, DbSession, OwnerOrManager
from app.docs import examples
from app.models import Supplier
from app.schemas.suppliers import CreateSupplierRequest, SupplierResponse, UpdateSupplierRequest
from app.services import suppliers as service

router = APIRouter(
    prefix="/suppliers",
    tags=["suppliers"],
    responses={
        401: examples.response(
            "Not logged in", examples.error("not_authenticated", "Could not validate credentials"), ErrorResponse
        )
    },
)

SUPPLIER_NOT_FOUND = "Supplier not found"

NOT_FOUND = {
    404: examples.response(
        "No such supplier in your pharmacy", examples.error("not_found", SUPPLIER_NOT_FOUND), ErrorResponse
    )
}
FORBIDDEN = {
    403: examples.response(
        "Only owners and managers can change suppliers",
        examples.error("forbidden", "You don't have permission to do this"),
        ErrorResponse,
    )
}
DUPLICATE = {
    409: examples.response(
        "Your pharmacy already has a supplier with this name (ignoring case)",
        {
            "error": {
                "code": "conflict",
                "message": service.DUPLICATE_NAME_MESSAGE,
                "details": [{"field": "name", "supplier_id": examples.SUPPLIER_ID}],
            }
        },
        ErrorResponse,
    )
}
INVALID = {422: examples.response("Invalid request (see error.details)", examples.VALIDATION_ERROR, ErrorResponse)}

SupplierSort = sort_param(
    {"name": Supplier.name, "created_at": Supplier.created_at},
    default="name",
    tie_breaker=Supplier.id,
)


def pharmacy_supplier(
    supplier_id: Annotated[uuid.UUID, Path(description="The supplier's id", examples=[examples.SUPPLIER_ID])],
    current_user: CurrentUser,
    db: DbSession,
) -> Supplier:
    """The supplier in the URL, only if it belongs to the caller's pharmacy."""
    supplier = service.get_pharmacy_supplier(db, current_user.pharmacy_id, supplier_id)
    if supplier is None:
        raise NotFound(SUPPLIER_NOT_FOUND)
    return supplier


PharmacySupplier = Annotated[Supplier, Depends(pharmacy_supplier)]


def duplicate_name(error: service.DuplicateSupplierName) -> Conflict:
    details = [{"field": "name", "supplier_id": str(error.existing_id)}] if error.existing_id else []
    return Conflict(service.DUPLICATE_NAME_MESSAGE, details=details)


@router.get(
    "",
    response_model=Page[SupplierResponse],
    responses={200: examples.response("A page of suppliers", examples.SUPPLIER_PAGE)} | INVALID,
)
def list_suppliers(
    current_user: CurrentUser,
    db: DbSession,
    page: Pagination = Depends(),
    order_by: list = Depends(SupplierSort),
    q: str | None = Query(None, min_length=1, max_length=100, description="Search the name", examples=["mainland"]),
    is_active: bool = Query(True, description="true (the default): active suppliers; false: archived ones"),
):
    """Your pharmacy's suppliers, a page at a time. Archived suppliers are
    hidden unless you ask for `is_active=false`."""
    query = service.suppliers_query(current_user.pharmacy_id, q=q, is_active=is_active)
    return paginate(db, query, page, order_by, SupplierResponse.model_validate)


@router.get(
    "/{supplier_id}",
    response_model=SupplierResponse,
    responses={200: examples.response("The supplier", examples.SUPPLIER)} | NOT_FOUND | INVALID,
)
def get_supplier(supplier: PharmacySupplier):
    """One supplier, archived or not."""
    return supplier


@router.post(
    "",
    response_model=SupplierResponse,
    status_code=status.HTTP_201_CREATED,
    responses={201: examples.response("The new supplier", examples.SUPPLIER)} | FORBIDDEN | DUPLICATE | INVALID,
)
def create_supplier(body: CreateSupplierRequest, user: OwnerOrManager, db: DbSession):
    """Add a supplier to your pharmacy. **Owners and managers only.**"""
    try:
        return service.create_supplier(db, user.pharmacy_id, body.model_dump())
    except service.DuplicateSupplierName as error:
        raise duplicate_name(error) from None


@router.patch(
    "/{supplier_id}",
    response_model=SupplierResponse,
    responses={200: examples.response("The updated supplier", examples.SUPPLIER_2)}
    | FORBIDDEN
    | NOT_FOUND
    | DUPLICATE
    | INVALID,
)
def update_supplier(body: UpdateSupplierRequest, user: OwnerOrManager, supplier: PharmacySupplier, db: DbSession):
    """Change any of a supplier's fields. Send `is_active: false` to archive it
    and `true` to restore it. **Owners and managers only.**"""
    try:
        return service.update_supplier(db, supplier, body.changes())
    except service.DuplicateSupplierName as error:
        raise duplicate_name(error) from None
