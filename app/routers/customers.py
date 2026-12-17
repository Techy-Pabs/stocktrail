"""Customers: /api/v1/customers.

Everyone in the pharmacy can list, read and add customers (counter staff add
them while selling); only owners and managers can change or archive them. A
customer from another pharmacy gets the same 404 as one that doesn't exist.
There is no DELETE: customers are archived (is_active=false), because sales
point at them.
"""

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, Path, Query, status

from app.core.errors import ErrorResponse, NotFound
from app.core.paging import Page, Pagination, paginate, sort_param
from app.dependencies import CurrentUser, DbSession, OwnerOrManager
from app.docs import examples
from app.models import Customer
from app.schemas.customers import CreateCustomerRequest, CustomerResponse, UpdateCustomerRequest
from app.services import customers as service

router = APIRouter(
    prefix="/customers",
    tags=["customers"],
    responses={
        401: examples.response(
            "Not logged in", examples.error("not_authenticated", "Could not validate credentials"), ErrorResponse
        )
    },
)

CUSTOMER_NOT_FOUND = "Customer not found"

NOT_FOUND = {
    404: examples.response(
        "No such customer in your pharmacy", examples.error("not_found", CUSTOMER_NOT_FOUND), ErrorResponse
    )
}
FORBIDDEN = {
    403: examples.response(
        "Only owners and managers can change customers",
        examples.error("forbidden", "You don't have permission to do this"),
        ErrorResponse,
    )
}
INVALID = {422: examples.response("Invalid request (see error.details)", examples.VALIDATION_ERROR, ErrorResponse)}

CustomerSort = sort_param(
    {"full_name": Customer.full_name, "created_at": Customer.created_at},
    default="full_name",
    tie_breaker=Customer.id,
)


def pharmacy_customer(
    customer_id: Annotated[uuid.UUID, Path(description="The customer's id", examples=[examples.CUSTOMER_ID])],
    current_user: CurrentUser,
    db: DbSession,
) -> Customer:
    """The customer in the URL, only if they belong to the caller's pharmacy."""
    customer = service.get_pharmacy_customer(db, current_user.pharmacy_id, customer_id)
    if customer is None:
        raise NotFound(CUSTOMER_NOT_FOUND)
    return customer


PharmacyCustomer = Annotated[Customer, Depends(pharmacy_customer)]


@router.get(
    "",
    response_model=Page[CustomerResponse],
    responses={200: examples.response("A page of customers", examples.CUSTOMER_PAGE)} | INVALID,
)
def list_customers(
    current_user: CurrentUser,
    db: DbSession,
    page: Pagination = Depends(),
    order_by: list = Depends(CustomerSort),
    q: str | None = Query(
        None, min_length=1, max_length=100, description="Search full name, phone and email", examples=["chidinma"]
    ),
    is_active: bool = Query(True, description="true (the default): active customers; false: archived ones"),
):
    """Your pharmacy's customers, a page at a time. Archived customers are
    hidden unless you ask for `is_active=false`."""
    query = service.customers_query(current_user.pharmacy_id, q=q, is_active=is_active)
    return paginate(db, query, page, order_by, CustomerResponse.model_validate)


@router.get(
    "/{customer_id}",
    response_model=CustomerResponse,
    responses={200: examples.response("The customer", examples.CUSTOMER)} | NOT_FOUND | INVALID,
)
def get_customer(customer: PharmacyCustomer):
    """One customer, archived or not."""
    return customer


@router.post(
    "",
    response_model=CustomerResponse,
    status_code=status.HTTP_201_CREATED,
    responses={201: examples.response("The new customer", examples.CUSTOMER)} | INVALID,
)
def create_customer(body: CreateCustomerRequest, current_user: CurrentUser, db: DbSession):
    """Add a customer to your pharmacy. Contact details only: don't record
    anything medical about them."""
    return service.create_customer(db, current_user.pharmacy_id, body.model_dump())


@router.patch(
    "/{customer_id}",
    response_model=CustomerResponse,
    responses={200: examples.response("The updated customer", examples.CUSTOMER_2)} | FORBIDDEN | NOT_FOUND | INVALID,
)
def update_customer(body: UpdateCustomerRequest, user: OwnerOrManager, customer: PharmacyCustomer, db: DbSession):
    """Change any of a customer's fields. Send `is_active: false` to archive
    them and `true` to restore them. **Owners and managers only.**"""
    return service.update_customer(db, customer, body.changes())
