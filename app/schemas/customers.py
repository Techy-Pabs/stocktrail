"""Request and response bodies for customers (/api/v1/customers).

Contact details only: Stocktrail doesn't store medical or prescription
information, so there is no notes field.
"""

import uuid
from datetime import datetime
from typing import Self

from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.docs import examples
from app.schemas.common import LowercaseEmail, Name, Phone, StrictRequest


class CreateCustomerRequest(StrictRequest):
    # No pharmacy here: the customer always joins the caller's pharmacy
    model_config = ConfigDict(json_schema_extra={"examples": [examples.CREATE_CUSTOMER]})

    full_name: Name
    phone: Phone | None = None
    email: LowercaseEmail | None = Field(None, description="Stored lowercase")


# Fields that may be set to null (cleared) in a PATCH; the rest are required values
CLEARABLE_FIELDS = {"phone", "email"}


class UpdateCustomerRequest(StrictRequest):
    """Only the fields sent are changed. At least one is required.
    phone and email can be cleared with null."""

    model_config = ConfigDict(json_schema_extra={"examples": examples.UPDATE_CUSTOMER})

    full_name: Name | None = None
    phone: Phone | None = None
    email: LowercaseEmail | None = None
    is_active: bool | None = Field(None, description="false archives the customer, true restores them")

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


class CustomerResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True, json_schema_extra={"examples": [examples.CUSTOMER]})

    id: uuid.UUID
    full_name: str
    phone: str | None
    email: str | None
    is_active: bool
    created_at: datetime
    updated_at: datetime
