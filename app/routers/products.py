"""The product catalogue: /api/v1/products.

Everyone in the pharmacy can list, read and look up products and see their
stock and batches; owners and managers can add and change products, and are
the only ones shown what a batch cost. A product from another pharmacy gets the
same 404 as one that doesn't exist. There is no DELETE: products are
archived (is_active=false), because stock and sales will point at them.
"""

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, Path, Query, status
from fastapi.exceptions import RequestValidationError
from sqlalchemy.orm import Session

from app.core.barcodes import InvalidBarcode, normalize_barcode
from app.core.errors import Conflict, ErrorResponse, NotFound
from app.core.paging import Page, Pagination, count, paginate, sort_param
from app.dependencies import CurrentUser, DbSession, OwnerOrManager, can_see_costs
from app.docs import examples
from app.models import Product, ProductForm
from app.schemas.products import CreateProductRequest, ProductFields, ProductResponse, UpdateProductRequest
from app.schemas.stock import BatchResponse, BatchWithCostResponse
from app.services import products as service
from app.services import stock

router = APIRouter(
    prefix="/products",
    tags=["products"],
    responses={
        401: examples.response(
            "Not logged in", examples.error("not_authenticated", "Could not validate credentials"), ErrorResponse
        )
    },
)

PRODUCT_NOT_FOUND = "Product not found"

NOT_FOUND = {
    404: examples.response(
        "No such product in your pharmacy", examples.error("not_found", PRODUCT_NOT_FOUND), ErrorResponse
    )
}
FORBIDDEN = {
    403: examples.response(
        "Only owners and managers can change products",
        examples.error("forbidden", "You don't have permission to do this"),
        ErrorResponse,
    )
}
DUPLICATE = {
    409: examples.response(
        "Another product in your pharmacy has this barcode",
        {
            "error": {
                "code": "conflict",
                "message": service.DUPLICATE_BARCODE_MESSAGE,
                "details": [{"field": "barcode", "product_id": examples.AMOXICILLIN_ID}],
            }
        },
        ErrorResponse,
    )
}
INVALID = {422: examples.response("Invalid request (see error.details)", examples.VALIDATION_ERROR, ErrorResponse)}

ProductSort = sort_param(
    {"name": Product.name, "created_at": Product.created_at, "selling_price_kobo": Product.selling_price_kobo},
    default="name",
    tie_breaker=Product.id,
)


def pharmacy_product(
    product_id: Annotated[uuid.UUID, Path(description="The product's id", examples=[examples.PARACETAMOL_ID])],
    current_user: CurrentUser,
    db: DbSession,
) -> Product:
    """The product in the URL, only if it belongs to the caller's pharmacy."""
    product = service.get_pharmacy_product(db, current_user.pharmacy_id, product_id)
    if product is None:
        raise NotFound(PRODUCT_NOT_FOUND)
    return product


PharmacyProduct = Annotated[Product, Depends(pharmacy_product)]


def with_quantities(db: Session, pharmacy_id: uuid.UUID, products: list[Product]) -> list[ProductResponse]:
    """The products as responses, with their stock from ONE query however many there are."""
    levels = stock.stock_levels(db, pharmacy_id, [product.id for product in products])
    return [
        ProductResponse(
            **ProductFields.model_validate(product).model_dump(),
            quantity_on_hand=levels[product.id].on_hand,
            quantity_sellable=levels[product.id].sellable,
        )
        for product in products
    ]


def with_quantity(db: Session, product: Product) -> ProductResponse:
    return with_quantities(db, product.pharmacy_id, [product])[0]


def duplicate_barcode(error: service.DuplicateBarcode) -> Conflict:
    details = [{"field": "barcode", "product_id": str(error.existing_id)}] if error.existing_id else []
    return Conflict(service.DUPLICATE_BARCODE_MESSAGE, details=details)


@router.get(
    "",
    response_model=Page[ProductResponse],
    responses={200: examples.response("A page of products", examples.PRODUCT_PAGE)} | INVALID,
)
def list_products(
    current_user: CurrentUser,
    db: DbSession,
    page: Pagination = Depends(),
    order_by: list = Depends(ProductSort),
    q: str | None = Query(
        None, min_length=1, max_length=100, description="Search name and generic name", examples=["paracetamol"]
    ),
    form: ProductForm | None = Query(None, description="Only products in this form"),
    is_active: bool = Query(True, description="true (the default): active products; false: archived ones"),
):
    """Your pharmacy's products with their stock, a page at a time. Archived
    products are hidden unless you ask for `is_active=false`."""
    query = service.products_query(current_user.pharmacy_id, q=q, form=form, is_active=is_active)
    found = paginate(db, query, page, order_by)
    items = with_quantities(db, current_user.pharmacy_id, found.items)
    return Page(items=items, total=found.total, limit=found.limit, offset=found.offset)


# Declared before /{product_id}, so "barcode" is never read as a product id
@router.get(
    "/barcode/{code}",
    response_model=ProductResponse,
    responses={
        200: examples.response("The product with this barcode", examples.PRODUCT),
        404: examples.response(
            "No product in your pharmacy has this barcode",
            examples.error("not_found", "No product in your pharmacy has this barcode"),
            ErrorResponse,
        ),
    }
    | INVALID,
)
def find_by_barcode(
    code: Annotated[
        str,
        Path(
            description="The scanned or typed barcode (EAN-13, UPC-A or EAN-8). Spaces are ignored, and a "
            "UPC-A finds the same product as its EAN-13 form.",
            openapi_examples={
                "ean13": {"summary": "EAN-13", "value": examples.PARACETAMOL_BARCODE},
                "upca": {"summary": "UPC-A (12 digits)", "value": examples.UPC_A_BARCODE},
                "ean8": {"summary": "EAN-8", "value": examples.EAN_8_BARCODE},
            },
        ),
    ],
    current_user: CurrentUser,
    db: DbSession,
):
    """Find a product by scanning its barcode. Archived products are found too
    (check `is_active`), so a scan never makes a duplicate product."""
    try:
        barcode = normalize_barcode(code)
    except InvalidBarcode as error:
        # The same 422 as any other invalid value (the code itself isn't echoed)
        raise RequestValidationError(
            [{"type": "value_error", "loc": ("path", "code"), "msg": str(error), "input": code}]
        ) from None
    product = service.find_by_barcode(db, current_user.pharmacy_id, barcode)
    if product is None:
        raise NotFound("No product in your pharmacy has this barcode")
    return with_quantity(db, product)


@router.get(
    "/{product_id}",
    response_model=ProductResponse,
    responses={200: examples.response("The product", examples.PRODUCT)} | NOT_FOUND | INVALID,
)
def get_product(product: PharmacyProduct, db: DbSession):
    """One product with its stock, archived or not."""
    return with_quantity(db, product)


@router.get(
    "/{product_id}/batches",
    response_model=Page[BatchWithCostResponse] | Page[BatchResponse],
    responses={
        200: examples.response_by_role(
            "A page of batches, soonest expiry first. `unit_cost_kobo` is only there for owners and managers",
            {
                "owner_or_manager": ("Owners and managers", examples.BATCH_PAGE),
                "staff": ("Staff (no unit_cost_kobo)", examples.BATCH_PAGE_FOR_STAFF),
            },
        )
    }
    | NOT_FOUND
    | INVALID,
)
def list_product_batches(
    product: PharmacyProduct,
    current_user: CurrentUser,
    db: DbSession,
    page: Pagination = Depends(),
    in_stock: bool = Query(
        True, description="true (the default): only batches with stock left; false: all batches, empty ones included"
    ),
):
    """A product's batches in the order to use them up (FEFO: first expired,
    first out): soonest expiry first, batches that don't expire last, then the
    oldest received. Expired batches that still have stock are listed too, with
    a negative `days_until_expiry`. `sellable` says whether a sale can take
    from the batch today: it has stock left and doesn't expire today or earlier.

    Owners and managers also see each batch's `unit_cost_kobo`. For staff the
    field is left out.
    """
    include_cost = can_see_costs(current_user)
    query = stock.product_batches_query(current_user.pharmacy_id, product.id, in_stock_only=in_stock)
    rows = db.execute(query.order_by(*stock.FEFO_ORDER).limit(page.limit).offset(page.offset)).all()
    item_type = BatchWithCostResponse if include_cost else BatchResponse
    return Page[item_type](
        items=stock.batch_details(rows, include_cost=include_cost),
        total=count(db, query),
        limit=page.limit,
        offset=page.offset,
    )


@router.post(
    "",
    response_model=ProductResponse,
    status_code=status.HTTP_201_CREATED,
    responses={201: examples.response("The new product, with no stock yet", examples.NEW_PRODUCT)}
    | FORBIDDEN
    | DUPLICATE
    | INVALID,
)
def create_product(body: CreateProductRequest, user: OwnerOrManager, db: DbSession):
    """Add a product to your pharmacy's catalogue. **Owners and managers only.**"""
    try:
        product = service.create_product(db, user.pharmacy_id, body.model_dump())
    except service.DuplicateBarcode as error:
        raise duplicate_barcode(error) from None
    return with_quantity(db, product)


@router.patch(
    "/{product_id}",
    response_model=ProductResponse,
    responses={200: examples.response("The updated product", examples.AMOXICILLIN)}
    | FORBIDDEN
    | NOT_FOUND
    | DUPLICATE
    | INVALID,
)
def update_product(body: UpdateProductRequest, user: OwnerOrManager, product: PharmacyProduct, db: DbSession):
    """Change any of a product's fields. Send `is_active: false` to archive it
    and `true` to restore it. **Owners and managers only.**"""
    try:
        product = service.update_product(db, product, body.changes())
    except service.DuplicateBarcode as error:
        raise duplicate_barcode(error) from None
    return with_quantity(db, product)
