"""Field types and base classes shared by every request schema."""

from typing import Annotated

from pydantic import AfterValidator, BaseModel, ConfigDict, EmailStr, Field, StringConstraints

# Same rules as ShopAssist. max_length stops someone sending a huge password
# to make the server spend a long time hashing it.
NewPassword = Annotated[str, Field(min_length=8, max_length=128)]
# No min_length when checking an existing password: login shouldn't hint at the rules
ExistingPassword = Annotated[str, Field(max_length=128)]
LowercaseEmail = Annotated[EmailStr, AfterValidator(str.lower)]
# Surrounding spaces removed, then must not be empty
Name = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]
# Digits, spaces, "+", "-" and brackets, with at least one digit:
# "+234 803 555 0142", "0802-555-0177" and "(01) 555 0100" are all fine
Phone = Annotated[
    str,
    StringConstraints(strip_whitespace=True, min_length=1, max_length=30, pattern=r"^[0-9+()\- ]*[0-9][0-9+()\- ]*$"),
]


class StrictRequest(BaseModel):
    # Unknown fields are an error (422), not silently ignored. In particular a
    # client can never send a pharmacy_id: it always comes from the logged in user.
    model_config = ConfigDict(extra="forbid")
