"""Request and response bodies for sales (/api/v1/sales). No response here
has a cost price in it: only what the customer paid."""

import uuid
from datetime import date, datetime
from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field

from app.docs import examples
from app.models import PaymentMethod
from app.schemas.common import StrictRequest
from app.schemas.stock import UserRef

MAX_LINES = 200
MAX_QUANTITY = 100_000

# strict: real JSON whole numbers only, never "2", 2.5 or true
Quantity = Annotated[int, Field(strict=True, ge=1, le=MAX_QUANTITY, description="How many units to sell")]


class SaleLineRequest(StrictRequest):
    product_id: uuid.UUID
    quantity: Quantity


class CreateSaleRequest(StrictRequest):
    # No pharmacy, seller, time or price here: the pharmacy and seller come
    # from the logged in user, the time from the database's clock, and each
    # price from the product. Sending any of them is a 422.
    model_config = ConfigDict(json_schema_extra={"examples": [examples.CREATE_SALE]})

    customer_id: uuid.UUID | None = Field(None, description="An active customer of your pharmacy")
    payment_method: PaymentMethod
    lines: list[SaleLineRequest] = Field(
        min_length=1, max_length=MAX_LINES, description="Each product once; 1 to 200 lines"
    )


class CustomerRef(BaseModel):
    id: uuid.UUID
    full_name: str


class AllocationResponse(BaseModel):
    """Where some of a line's stock came from."""

    batch_id: uuid.UUID
    batch_number: str
    expiry_date: date | None
    quantity: int


class SaleLineResponse(BaseModel):
    id: uuid.UUID = Field(description="The sale line's id: what a return names (sale_line_id)")
    product_id: uuid.UUID
    product_name: str
    barcode: str | None
    unit: str
    quantity: int
    unit_price_kobo: int = Field(description="The product's selling price when it was sold")
    line_total_kobo: int = Field(description="quantity x unit_price_kobo")
    quantity_returned: int = Field(description="How many of quantity have been returned so far")
    allocations: list[AllocationResponse] = Field(
        description="The batches the stock was taken from, soonest expiry first"
    )


class SaleResponse(BaseModel):
    model_config = ConfigDict(json_schema_extra={"examples": [examples.SALE]})

    id: uuid.UUID
    customer: CustomerRef | None
    sold_by: UserRef
    payment_method: PaymentMethod
    sold_at: datetime
    total_kobo: int = Field(description="The sum of the line totals")
    lines: list[SaleLineResponse]


class SaleSummary(BaseModel):
    """A sale in a list: its total, without the lines."""

    model_config = ConfigDict(json_schema_extra={"examples": [examples.SALE_SUMMARY]})

    id: uuid.UUID
    customer: CustomerRef | None
    sold_by: UserRef
    payment_method: PaymentMethod
    sold_at: datetime
    total_kobo: int
    line_count: int
