"""Request and response bodies for returns (POST /api/v1/sales/{sale_id}/returns,
/api/v1/returns). No cost prices: refunds are what the customer paid."""

import uuid
from datetime import date, datetime
from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field, StringConstraints

from app.docs import examples
from app.schemas.common import StrictRequest
from app.schemas.sales import MAX_LINES, MAX_QUANTITY
from app.schemas.stock import UserRef

# Surrounding spaces removed, then 1 to 500 characters
Reason = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=500)]
# strict: real JSON whole numbers only, never "2", 2.5 or true
Quantity = Annotated[int, Field(strict=True, ge=1, le=MAX_QUANTITY, description="How many units came back")]


class ReturnLineRequest(StrictRequest):
    sale_line_id: uuid.UUID = Field(description="A line of this sale: its id in the sale's lines")
    quantity: Quantity


class CreateReturnRequest(StrictRequest):
    # No pharmacy, user, time, price or refund here: the pharmacy and user
    # come from the logged in user, the time from the database's clock, and
    # each refund from the price on the sale line. Sending any of them is a 422.
    model_config = ConfigDict(json_schema_extra={"examples": [examples.CREATE_RETURN]})

    reason: Reason = Field(description="Why the goods came back, e.g. bought too many, wrong product")
    lines: list[ReturnLineRequest] = Field(
        min_length=1, max_length=MAX_LINES, description="Each sale line once; 1 to 200 lines"
    )


class ReturnedBatchResponse(BaseModel):
    """A batch some of a line's stock went back into."""

    batch_id: uuid.UUID
    batch_number: str
    expiry_date: date | None
    quantity: int


class ReturnLineResponse(BaseModel):
    sale_line_id: uuid.UUID
    product_id: uuid.UUID
    product_name: str
    barcode: str | None
    unit: str
    quantity: int
    unit_price_kobo: int = Field(description="The price paid, from the sale line")
    refund_kobo: int = Field(description="quantity x unit_price_kobo")
    batches: list[ReturnedBatchResponse] = Field(
        description="The batches the stock went back into: those the sale took it from, the last one taken first"
    )


class ReturnResponse(BaseModel):
    model_config = ConfigDict(json_schema_extra={"examples": [examples.RETURN]})

    id: uuid.UUID
    sale_id: uuid.UUID
    processed_by: UserRef
    returned_at: datetime
    reason: str
    refund_total_kobo: int = Field(description="The sum of the line refunds")
    lines: list[ReturnLineResponse]


class ReturnSummary(BaseModel):
    """A return in a list: its total, without the lines."""

    model_config = ConfigDict(json_schema_extra={"examples": [examples.RETURN_SUMMARY]})

    id: uuid.UUID
    sale_id: uuid.UUID
    processed_by: UserRef
    returned_at: datetime
    reason: str
    refund_total_kobo: int
    line_count: int
