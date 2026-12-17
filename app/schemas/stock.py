"""Request and response bodies for stock: receipts and the ledger
(/api/v1/stock), and a product's batches (/api/v1/products/{id}/batches)."""

import uuid
from datetime import date, datetime
from typing import Annotated

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, StringConstraints

from app.docs import examples
from app.models import MovementType
from app.models.product import MAX_INTEGER
from app.schemas.common import StrictRequest

MAX_LINES = 200
MAX_QUANTITY = 1_000_000

BatchNumber = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=50)]
Reference = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100)]
Notes = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=1000)]
# strict: real JSON whole numbers only, never "24", 24.5 or true
Quantity = Annotated[int, Field(strict=True, ge=1, le=MAX_QUANTITY, description="How many units arrived")]
UnitCost = Annotated[
    int, Field(strict=True, ge=0, le=MAX_INTEGER, description="Cost of one unit, in whole kobo (100 kobo = 1 naira)")
]


class ReceiptLineRequest(StrictRequest):
    """One batch of one product in the delivery."""

    product_id: uuid.UUID
    batch_number: BatchNumber = Field(description="The batch or lot number printed on the pack, e.g. PA2611")
    expiry_date: date | None = Field(
        None, description="Must be after today and after the received date. Leave out for products that don't expire."
    )
    quantity: Quantity
    unit_cost_kobo: UnitCost


class CreateReceiptRequest(StrictRequest):
    # No pharmacy and no receiving user here: both come from the logged in user
    model_config = ConfigDict(json_schema_extra={"examples": [examples.CREATE_RECEIPT]})

    supplier_id: uuid.UUID | None = Field(None, description="An active supplier of your pharmacy")
    reference: Reference | None = Field(None, description="The supplier's invoice or delivery note number")
    received_at: AwareDatetime | None = Field(
        None, description="When the stock arrived, with a time zone. Defaults to now; never in the future."
    )
    notes: Notes | None = None
    lines: list[ReceiptLineRequest] = Field(min_length=1, max_length=MAX_LINES)


class SupplierRef(BaseModel):
    id: uuid.UUID
    name: str


class UserRef(BaseModel):
    id: uuid.UUID
    full_name: str


class ReceiptLineResponse(BaseModel):
    batch_id: uuid.UUID
    product_id: uuid.UUID
    product_name: str
    barcode: str | None
    unit: str
    batch_number: str
    expiry_date: date | None
    quantity: int
    unit_cost_kobo: int
    line_total_kobo: int = Field(description="quantity x unit_cost_kobo")


class ReceiptResponse(BaseModel):
    model_config = ConfigDict(json_schema_extra={"examples": [examples.RECEIPT]})

    id: uuid.UUID
    supplier: SupplierRef | None
    reference: str | None
    received_at: datetime
    received_by: UserRef
    notes: str | None
    created_at: datetime
    lines: list[ReceiptLineResponse]
    total_cost_kobo: int = Field(description="The sum of the line totals")


class ReceiptSummary(BaseModel):
    """A receipt in a list: its totals, without the lines."""

    model_config = ConfigDict(json_schema_extra={"examples": [examples.RECEIPT_SUMMARY]})

    id: uuid.UUID
    supplier: SupplierRef | None
    reference: str | None
    received_at: datetime
    received_by: UserRef
    line_count: int
    total_cost_kobo: int


class BatchResponse(BaseModel):
    """A batch as staff see it: no cost."""

    model_config = ConfigDict(json_schema_extra={"examples": [examples.BATCH_FOR_STAFF]})

    id: uuid.UUID
    batch_number: str
    expiry_date: date | None
    days_until_expiry: int | None = Field(
        description="Days from today (Lagos time) to the expiry date: 0 on the day itself, negative once "
        "it has passed, null when the batch doesn't expire"
    )
    quantity_left: int
    received_at: datetime
    receipt_id: uuid.UUID
    sellable: bool = Field(
        description="Whether a sale can take from this batch today: it has stock left, and no expiry date "
        "or one after today"
    )


class BatchWithCostResponse(BatchResponse):
    """A batch as owners and managers see it, with what the pharmacy paid."""

    model_config = ConfigDict(json_schema_extra={"examples": [examples.BATCH]})

    unit_cost_kobo: int = Field(description="Cost of one unit. Owners and managers only: staff never get this field")


class MovementResponse(BaseModel):
    """One row of the stock ledger."""

    model_config = ConfigDict(json_schema_extra={"examples": [examples.MOVEMENT]})

    id: uuid.UUID
    product_id: uuid.UUID
    product_name: str
    batch_id: uuid.UUID
    batch_number: str
    movement_type: MovementType
    quantity: int = Field(description="Positive added stock, negative took it away")
    reason: str | None
    receipt_id: uuid.UUID | None = Field(description="The receipt it arrived on, for received stock")
    created_by: UserRef
    created_at: datetime
