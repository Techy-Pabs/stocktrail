"""Request and response bodies for suppliers (/api/v1/suppliers)."""

import uuid
from datetime import datetime
from typing import Annotated, Self

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator

from app.docs import examples
from app.schemas.common import LowercaseEmail, Name, StrictRequest

# Digits, spaces, "+", "-" and brackets, with at least one digit:
# "+234 803 555 0142", "0802-555-0177" and "(01) 555 0100" are all fine
Phone = Annotated[
    str,
    StringConstraints(strip_whitespace=True, min_length=1, max_length=30, pattern=r"^[0-9+()\- ]*[0-9][0-9+()\- ]*$"),
]
Address = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=500)]


class CreateSupplierRequest(StrictRequest):
    # No pharmacy here: the supplier always joins the caller's pharmacy
    model_config = ConfigDict(json_schema_extra={"examples": [examples.CREATE_SUPPLIER]})

    name: Name = Field(description="Unique in your pharmacy, ignoring case")
    phone: Phone | None = None
    email: LowercaseEmail | None = Field(None, description="Stored lowercase")
    address: Address | None = None


# Fields that may be set to null (cleared) in a PATCH; the rest are required values
CLEARABLE_FIELDS = {"phone", "email", "address"}


class UpdateSupplierRequest(StrictRequest):
    """Only the fields sent are changed. At least one is required.
    phone, email and address can be cleared with null."""

    model_config = ConfigDict(json_schema_extra={"examples": examples.UPDATE_SUPPLIER})

    name: Name | None = None
    phone: Phone | None = None
    email: LowercaseEmail | None = None
    address: Address | None = None
    is_active: bool | None = Field(None, description="false archives the supplier, true restores it")

    @model_validator(mode="after")
    def check_fields(self) -> Self:
        if not self.model_fields_set:
            raise ValueError("Send at least one field to change")
        for name in self.model_fields_set - CLEARABLE_FIELDS:
            if getattr(self, name) is None:
                raise ValueError(f"{name} can't be null; leave it out to keep the current value")
        return self

    def changes(self) -> dict:
        """Only the fields the client sent, with their new values (None clears)."""
        return {name: getattr(self, name) for name in self.model_fields_set}


class SupplierResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True, json_schema_extra={"examples": [examples.SUPPLIER]})

    id: uuid.UUID
    name: str
    phone: str | None
    email: str | None
    address: str | None
    is_active: bool
    created_at: datetime
    updated_at: datetime
