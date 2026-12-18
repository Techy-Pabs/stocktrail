"""Realistic examples for every endpoint in the Swagger docs.

All barcodes here are made up, from the in-store range: they start with 2
(20 to 29), which GS1 reserves for codes a shop prints for itself, so they
never match a real product. Their check digits are valid.
tests/test_docs.py checks every barcode in the docs is valid.
"""

PHARMACY_ID = "3f2c9a4e-8b1d-4c6a-9e2f-1a7b5c3d9e01"
OWNER_ID = "7a1e4b2c-5d3f-4e8a-b6c9-0d2f1e3a4b5c"
STAFF_ID = "9c3b5d7e-1f2a-4b6c-8d0e-2f4a6b8c0d1e"
PARACETAMOL_ID = "b2d4f6a8-0c1e-4a3b-9d5f-7e9a1c3b5d7f"
AMOXICILLIN_ID = "c4e6a8b0-2d4f-4b5c-8e7a-9b1d3f5a7c9e"
CREATED = "2026-11-14T09:30:00Z"
UPDATED = "2026-11-14T15:45:00Z"
# Shaped like a real token (header.payload.signature) but not a real one
EXAMPLE_TOKEN = "eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9.example-payload.example-signature"

# Made-up barcodes with valid check digits
PARACETAMOL_BARCODE = "2012345678903"  # EAN-13
AMOXICILLIN_BARCODE = "2012345679061"  # EAN-13
UPC_A_BARCODE = "212345678909"  # UPC-A (12 digits); stored as 0212345678909
EAN_8_BARCODE = "21234569"  # EAN-8

# --- Auth and me ---------------------------------------------------------------

REGISTER = {
    "pharmacy_name": "Yaba Community Pharmacy",
    "full_name": "Adaeze Okafor",
    "email": "adaeze@example.com",
    "password": "a-long-passphrase",
}
LOGIN = {"email": "adaeze@example.com", "password": "a-long-passphrase"}
TOKEN = {"access_token": EXAMPLE_TOKEN, "token_type": "bearer"}
CHANGE_PASSWORD = {"current_password": "a-long-passphrase", "new_password": "an-even-longer-passphrase"}

OWNER = {
    "id": OWNER_ID,
    "email": "adaeze@example.com",
    "full_name": "Adaeze Okafor",
    "role": "owner",
    "is_active": True,
    "created_at": CREATED,
}
PHARMACY = {"id": PHARMACY_ID, "name": "Yaba Community Pharmacy", "address": None, "created_at": CREATED}
REGISTERED = {"user": OWNER, "pharmacy": PHARMACY}
ME = {
    "id": OWNER_ID,
    "email": "adaeze@example.com",
    "full_name": "Adaeze Okafor",
    "role": "owner",
    "pharmacy": {"id": PHARMACY_ID, "name": "Yaba Community Pharmacy"},
}

# --- Users ---------------------------------------------------------------------

STAFF = {
    "id": STAFF_ID,
    "email": "tunde@example.com",
    "full_name": "Tunde Bakare",
    "role": "staff",
    "is_active": True,
    "created_at": "2026-11-14T10:05:00Z",
}
CREATE_USER = {
    "email": "tunde@example.com",
    "full_name": "Tunde Bakare",
    "role": "staff",
    "password": "starting-passphrase",
}
UPDATE_USER = [{"role": "manager"}, {"is_active": False}, {"full_name": "Tunde A. Bakare"}]
RESET_PASSWORD = {"new_password": "a-new-starting-passphrase"}
USER_PAGE = {"items": [OWNER, STAFF], "total": 2, "limit": 20, "offset": 0}

# --- Products ------------------------------------------------------------------

PRODUCT = {
    "id": PARACETAMOL_ID,
    "name": "Paracetamol 500 mg Tablets",
    "generic_name": "Paracetamol",
    "strength": "500 mg",
    "form": "tablet",
    "unit": "pack",
    "barcode": PARACETAMOL_BARCODE,
    "reorder_level": 20,
    "selling_price_kobo": 50000,
    "is_active": True,
    "created_at": CREATED,
    "updated_at": CREATED,
    "quantity_on_hand": 62,
    "quantity_sellable": 62,
}
# Just added, so nothing received yet
NEW_PRODUCT = PRODUCT | {"quantity_on_hand": 0, "quantity_sellable": 0}
AMOXICILLIN = {
    "id": AMOXICILLIN_ID,
    "name": "Amoxicillin 250 mg/5 ml Suspension, 100 ml",
    "generic_name": "Amoxicillin",
    "strength": "250 mg/5 ml",
    "form": "suspension",
    "unit": "bottle",
    "barcode": AMOXICILLIN_BARCODE,
    "reorder_level": 10,
    "selling_price_kobo": 185000,
    "is_active": True,
    "created_at": CREATED,
    "updated_at": UPDATED,
    "quantity_on_hand": 24,
    "quantity_sellable": 24,
}
CREATE_PRODUCT = {
    "name": "Paracetamol 500 mg Tablets",
    "generic_name": "Paracetamol",
    "strength": "500 mg",
    "form": "tablet",
    "unit": "pack",
    "barcode": PARACETAMOL_BARCODE,
    "reorder_level": 20,
    "selling_price_kobo": 50000,
}
UPDATE_PRODUCT = [
    {"selling_price_kobo": 55000},
    {"unit": "strip"},
    {"is_active": False},
    {"barcode": UPC_A_BARCODE},
    {"barcode": None},
]
PRODUCT_PAGE = {"items": [AMOXICILLIN, PRODUCT], "total": 2, "limit": 20, "offset": 0}

# --- Suppliers -----------------------------------------------------------------
# Made-up company names: no real distributor is meant

SUPPLIER_ID = "d6f8b0c2-4e6a-4c7d-9f1b-3a5c7e9b1d3f"
SUPPLIER = {
    "id": SUPPLIER_ID,
    "name": "Mainland Pharma Distributors Ltd",
    "phone": "+234 803 555 0142",
    "email": "orders@mainland-pharma.example.com",
    "address": "14 Ikorodu Road, Yaba, Lagos",
    "is_active": True,
    "created_at": CREATED,
    "updated_at": CREATED,
}
SUPPLIER_2 = {
    "id": "e8a0c2d4-6f8b-4d9e-8a2c-4b6d8f0a2c4e",
    "name": "Eko Medical Supplies",
    "phone": "0802 555 0177",
    "email": None,
    "address": None,
    "is_active": True,
    "created_at": CREATED,
    "updated_at": UPDATED,
}
CREATE_SUPPLIER = {
    "name": "Mainland Pharma Distributors Ltd",
    "phone": "+234 803 555 0142",
    "email": "orders@mainland-pharma.example.com",
    "address": "14 Ikorodu Road, Yaba, Lagos",
}
UPDATE_SUPPLIER = [{"phone": "+234 803 555 0199"}, {"is_active": False}, {"email": None}]
SUPPLIER_PAGE = {"items": [SUPPLIER_2, SUPPLIER], "total": 2, "limit": 20, "offset": 0}

# --- Stock receipts ------------------------------------------------------------
# Costs are below the selling prices above (paracetamol sells at 50000 kobo a
# pack, amoxicillin at 185000 a bottle). Batch numbers are made up.

RECEIPT_ID = "f1a3c5e7-9b0d-4f2a-8c4e-6a8c0e2a4c6e"
PARACETAMOL_BATCH_ID = "0a2c4e6f-8a1c-4e3a-9c5e-7a9c1e3a5c7e"
AMOXICILLIN_BATCH_ID = "1b3d5f7a-9c2e-4f4b-8d6f-8b0d2f4b6d8f"
RECEIVED = "2026-12-16T10:15:00Z"

CREATE_RECEIPT = {
    "supplier_id": SUPPLIER_ID,
    "reference": "INV-2026-0418",
    "received_at": RECEIVED,
    "notes": "Two cartons, seals intact",
    "lines": [
        {
            "product_id": PARACETAMOL_ID,
            "batch_number": "PA2611",
            "expiry_date": "2028-11-30",
            "quantity": 50,
            "unit_cost_kobo": 35000,
        },
        {
            "product_id": AMOXICILLIN_ID,
            "batch_number": "AM2609",
            "expiry_date": "2027-09-30",
            "quantity": 24,
            "unit_cost_kobo": 120000,
        },
    ],
}
RECEIPT = {
    "id": RECEIPT_ID,
    "supplier": {"id": SUPPLIER_ID, "name": "Mainland Pharma Distributors Ltd"},
    "reference": "INV-2026-0418",
    "received_at": RECEIVED,
    "received_by": {"id": OWNER_ID, "full_name": "Adaeze Okafor"},
    "notes": "Two cartons, seals intact",
    "created_at": RECEIVED,
    "lines": [
        {
            "batch_id": PARACETAMOL_BATCH_ID,
            "product_id": PARACETAMOL_ID,
            "product_name": "Paracetamol 500 mg Tablets",
            "barcode": PARACETAMOL_BARCODE,
            "unit": "pack",
            "batch_number": "PA2611",
            "expiry_date": "2028-11-30",
            "quantity": 50,
            "unit_cost_kobo": 35000,
            "line_total_kobo": 1750000,
        },
        {
            "batch_id": AMOXICILLIN_BATCH_ID,
            "product_id": AMOXICILLIN_ID,
            "product_name": "Amoxicillin 250 mg/5 ml Suspension, 100 ml",
            "barcode": AMOXICILLIN_BARCODE,
            "unit": "bottle",
            "batch_number": "AM2609",
            "expiry_date": "2027-09-30",
            "quantity": 24,
            "unit_cost_kobo": 120000,
            "line_total_kobo": 2880000,
        },
    ],
    "total_cost_kobo": 4630000,
}
RECEIPT_SUMMARY = {
    "id": RECEIPT_ID,
    "supplier": {"id": SUPPLIER_ID, "name": "Mainland Pharma Distributors Ltd"},
    "reference": "INV-2026-0418",
    "received_at": RECEIVED,
    "received_by": {"id": OWNER_ID, "full_name": "Adaeze Okafor"},
    "line_count": 2,
    "total_cost_kobo": 4630000,
}
RECEIPT_PAGE = {"items": [RECEIPT_SUMMARY], "total": 1, "limit": 20, "offset": 0}
RECEIPT_LINE_ERROR = {
    "error": {
        "code": "validation_error",
        "message": "The request contains invalid data",
        "details": [
            {
                "location": "body",
                "field": "lines[1].expiry_date",
                "message": "This batch has already expired or expires today: stock must expire after 2026-12-16",
            },
            {"location": "body", "field": "lines[2].product_id", "message": "Product not found"},
        ],
    }
}

# --- Batches and the ledger ------------------------------------------------------
# Paracetamol's batches as seen on 2026-12-16: 12 left of an older delivery, and
# the 50 from RECEIPT, which add up to PRODUCT's quantity_on_hand

BATCH_FOR_STAFF = {
    "id": "2c4e6a8b-0d3f-4a5c-9e7a-9c1e3a5c7e9a",
    "batch_number": "PA2503",
    "expiry_date": "2027-03-31",
    "days_until_expiry": 105,
    "quantity_left": 12,
    "received_at": CREATED,
    "receipt_id": "a3c5e7f9-1b2d-4c4e-8a6c-8e0a2c4e6a8c",
    "sellable": True,
}
BATCH_2_FOR_STAFF = {
    "id": PARACETAMOL_BATCH_ID,
    "batch_number": "PA2611",
    "expiry_date": "2028-11-30",
    "days_until_expiry": 715,
    "quantity_left": 50,
    "received_at": RECEIVED,
    "receipt_id": RECEIPT_ID,
    "sellable": True,
}
BATCH = BATCH_FOR_STAFF | {"unit_cost_kobo": 34000}
BATCH_2 = BATCH_2_FOR_STAFF | {"unit_cost_kobo": 35000}
BATCH_PAGE = {"items": [BATCH, BATCH_2], "total": 2, "limit": 20, "offset": 0}
BATCH_PAGE_FOR_STAFF = {"items": [BATCH_FOR_STAFF, BATCH_2_FOR_STAFF], "total": 2, "limit": 20, "offset": 0}

MOVEMENT = {
    "id": "3d5f7b9c-1e4a-4b6d-8f8b-0d2f4b6d8f0b",
    "product_id": PARACETAMOL_ID,
    "product_name": "Paracetamol 500 mg Tablets",
    "batch_id": PARACETAMOL_BATCH_ID,
    "batch_number": "PA2611",
    "movement_type": "received",
    "quantity": 50,
    "reason": None,
    "receipt_id": RECEIPT_ID,
    "created_by": {"id": OWNER_ID, "full_name": "Adaeze Okafor"},
    "created_at": RECEIVED,
}
MOVEMENT_2 = MOVEMENT | {
    "id": "4e6a8c0d-2f5b-4c7e-9a9c-1e3a5c7e9a1c",
    "product_id": AMOXICILLIN_ID,
    "product_name": "Amoxicillin 250 mg/5 ml Suspension, 100 ml",
    "batch_id": AMOXICILLIN_BATCH_ID,
    "batch_number": "AM2609",
    "quantity": 24,
}
MOVEMENT_PAGE = {"items": [MOVEMENT, MOVEMENT_2], "total": 2, "limit": 20, "offset": 0}

# --- Customers -------------------------------------------------------------------
# Made-up people, with phone numbers from the 555 range and example.com emails

CUSTOMER_ID = "5f7b9d1e-3a6c-4d8f-9b1d-2f4b6d8f0a2c"
CUSTOMER = {
    "id": CUSTOMER_ID,
    "full_name": "Chidinma Eze",
    "phone": "+234 803 555 0163",
    "email": "chidinma.eze@example.com",
    "is_active": True,
    "created_at": CREATED,
    "updated_at": CREATED,
}
CUSTOMER_2 = {
    "id": "6a8c0e2f-4b7d-4e9a-8c2e-3a5c7e9a1b3d",
    "full_name": "Emeka Nwosu",
    "phone": "0805 555 0191",
    "email": None,
    "is_active": True,
    "created_at": CREATED,
    "updated_at": UPDATED,
}
CREATE_CUSTOMER = {"full_name": "Chidinma Eze", "phone": "+234 803 555 0163", "email": "chidinma.eze@example.com"}
UPDATE_CUSTOMER = [{"phone": "0805 555 0191"}, {"is_active": False}, {"email": None}]
CUSTOMER_PAGE = {"items": [CUSTOMER, CUSTOMER_2], "total": 2, "limit": 20, "offset": 0}

# --- Sales ---------------------------------------------------------------------
# 15 packs of paracetamol take all 12 left in PA2503 (it expires first), then
# 3 from PA2611: the batches in BATCH_PAGE. Prices are the products' selling prices.

SALE_ID = "7b9d1f3a-5c8e-4fab-9d3f-4b6d8f0a2c4e"
PARACETAMOL_SALE_LINE_ID = "8c0e2a4b-6d9f-4a1c-8e3b-5c7e9a1b3d5f"
AMOXICILLIN_SALE_LINE_ID = "9d1f3b5c-7e0a-4b2d-9f4c-6d8f0b2c4e6a"
SOLD = "2026-12-17T11:20:00Z"
CREATE_SALE = {
    "customer_id": CUSTOMER_ID,
    "payment_method": "transfer",
    "lines": [{"product_id": PARACETAMOL_ID, "quantity": 15}, {"product_id": AMOXICILLIN_ID, "quantity": 1}],
}
SALE = {
    "id": SALE_ID,
    "customer": {"id": CUSTOMER_ID, "full_name": "Chidinma Eze"},
    "sold_by": {"id": STAFF_ID, "full_name": "Tunde Bakare"},
    "payment_method": "transfer",
    "sold_at": SOLD,
    "total_kobo": 935000,
    "lines": [
        {
            "id": PARACETAMOL_SALE_LINE_ID,
            "product_id": PARACETAMOL_ID,
            "product_name": "Paracetamol 500 mg Tablets",
            "barcode": PARACETAMOL_BARCODE,
            "unit": "pack",
            "quantity": 15,
            "unit_price_kobo": 50000,
            "line_total_kobo": 750000,
            "quantity_returned": 0,
            "allocations": [
                {
                    "batch_id": BATCH_FOR_STAFF["id"],
                    "batch_number": "PA2503",
                    "expiry_date": "2027-03-31",
                    "quantity": 12,
                },
                {
                    "batch_id": PARACETAMOL_BATCH_ID,
                    "batch_number": "PA2611",
                    "expiry_date": "2028-11-30",
                    "quantity": 3,
                },
            ],
        },
        {
            "id": AMOXICILLIN_SALE_LINE_ID,
            "product_id": AMOXICILLIN_ID,
            "product_name": "Amoxicillin 250 mg/5 ml Suspension, 100 ml",
            "barcode": AMOXICILLIN_BARCODE,
            "unit": "bottle",
            "quantity": 1,
            "unit_price_kobo": 185000,
            "line_total_kobo": 185000,
            "quantity_returned": 0,
            "allocations": [
                {"batch_id": AMOXICILLIN_BATCH_ID, "batch_number": "AM2609", "expiry_date": "2027-09-30", "quantity": 1}
            ],
        },
    ],
}
SALE_SUMMARY = {
    "id": SALE_ID,
    "customer": {"id": CUSTOMER_ID, "full_name": "Chidinma Eze"},
    "sold_by": {"id": STAFF_ID, "full_name": "Tunde Bakare"},
    "payment_method": "transfer",
    "sold_at": SOLD,
    "total_kobo": 935000,
    "line_count": 2,
}
SALE_PAGE = {"items": [SALE_SUMMARY], "total": 1, "limit": 20, "offset": 0}
INSUFFICIENT_STOCK = {
    "error": {
        "code": "insufficient_stock",
        "message": "There isn't enough sellable stock for every line, so nothing was sold",
        "details": [
            {"field": "lines[0].quantity", "product_id": PARACETAMOL_ID, "requested": 80, "available": 62},
        ],
    }
}
SALE_LINE_ERROR = {
    "error": {
        "code": "validation_error",
        "message": "The request contains invalid data",
        "details": [
            {
                "location": "body",
                "field": "lines[1].product_id",
                "message": "This product is already on lines[0]: send it as one line with the total quantity",
            },
            {"location": "body", "field": "lines[2].product_id", "message": "Product not found"},
        ],
    }
}

# --- Idempotency keys -------------------------------------------------------------

KEY_MISSING = {
    "error": {
        "code": "bad_request",
        "message": "The Idempotency-Key header is required. Send a new UUID with each new request, "
        "and the same one only when retrying it.",
        "details": [],
    }
}
_KEY_REUSED_MESSAGE = (
    "This Idempotency-Key was already used for a different request. Send a new key with each new request; "
    "reuse a key only to retry exactly the same request."
)
KEY_REUSED = {
    "error": {
        "code": "idempotency_key_reused",
        "message": _KEY_REUSED_MESSAGE,
        "details": [{"location": "header", "field": "Idempotency-Key", "message": _KEY_REUSED_MESSAGE}],
    }
}

# --- Returns ---------------------------------------------------------------------
# 4 of the 15 packs of paracetamol in SALE come back. The sale took 12 from
# PA2503 and then 3 from PA2611, so the last taken goes back first: 3 into
# PA2611, then 1 into PA2503. The refund is the price paid on the sale.

RETURN_ID = "a2c4e6f8-0b3d-4e5f-8a1c-3e5a7c9e1b3d"
RETURNED = "2026-12-18T09:05:00Z"
CREATE_RETURN = {
    "reason": "Bought too many; the packs are unopened",
    "lines": [{"sale_line_id": PARACETAMOL_SALE_LINE_ID, "quantity": 4}],
}
RETURN = {
    "id": RETURN_ID,
    "sale_id": SALE_ID,
    "processed_by": {"id": OWNER_ID, "full_name": "Adaeze Okafor"},
    "returned_at": RETURNED,
    "reason": "Bought too many; the packs are unopened",
    "refund_total_kobo": 200000,
    "lines": [
        {
            "sale_line_id": PARACETAMOL_SALE_LINE_ID,
            "product_id": PARACETAMOL_ID,
            "product_name": "Paracetamol 500 mg Tablets",
            "barcode": PARACETAMOL_BARCODE,
            "unit": "pack",
            "quantity": 4,
            "unit_price_kobo": 50000,
            "refund_kobo": 200000,
            "batches": [
                {
                    "batch_id": PARACETAMOL_BATCH_ID,
                    "batch_number": "PA2611",
                    "expiry_date": "2028-11-30",
                    "quantity": 3,
                },
                {
                    "batch_id": BATCH_FOR_STAFF["id"],
                    "batch_number": "PA2503",
                    "expiry_date": "2027-03-31",
                    "quantity": 1,
                },
            ],
        }
    ],
}
RETURN_SUMMARY = {
    "id": RETURN_ID,
    "sale_id": SALE_ID,
    "processed_by": {"id": OWNER_ID, "full_name": "Adaeze Okafor"},
    "returned_at": RETURNED,
    "reason": "Bought too many; the packs are unopened",
    "refund_total_kobo": 200000,
    "line_count": 1,
}
RETURN_PAGE = {"items": [RETURN_SUMMARY], "total": 1, "limit": 20, "offset": 0}
RETURN_ERROR = {
    "error": {
        "code": "validation_error",
        "message": "The request contains invalid data",
        "details": [
            {
                "location": "body",
                "field": "lines[0].quantity",
                "message": "Only 11 can still be returned: 15 sold, 4 already returned",
            },
            {"location": "body", "field": "lines[1].sale_line_id", "message": "This line isn't part of this sale"},
        ],
    }
}

# --- Health and errors -----------------------------------------------------------

HEALTH = {"status": "ok", "database": "ok"}

VALIDATION_ERROR = {
    "error": {
        "code": "validation_error",
        "message": "The request contains invalid data",
        "details": [
            {
                "location": "body",
                "field": "barcode",
                "message": "The check digit (the last digit) is wrong: it should be 3, not 4. "
                "Check the barcode for a mistyped or swapped digit.",
            }
        ],
    }
}


def error(code: str, message: str) -> dict:
    return {"error": {"code": code, "message": message, "details": []}}


def response(description: str, example: dict, model=None) -> dict:
    """A FastAPI `responses` entry showing this example in the docs."""
    entry = {"description": description, "content": {"application/json": {"example": example}}}
    if model is not None:
        entry["model"] = model
    return entry


def responses(description: str, named: dict[str, tuple[str, dict]], model=None) -> dict:
    """Like response(), with several examples. Swagger shows a menu to switch
    between them: {"name": (label, example), ...}."""
    entry = {
        "description": description,
        "content": {
            "application/json": {
                "examples": {name: {"summary": label, "value": example} for name, (label, example) in named.items()}
            }
        },
    }
    if model is not None:
        entry["model"] = model
    return entry


def response_by_role(description: str, by_role: dict[str, tuple[str, dict]]) -> dict:
    """Like response(), for a body that depends on the user's role:
    {"staff": (label, example), ...}."""
    return responses(description, by_role)


def replayable(description: str, example: dict) -> dict:
    """The success response of a route that takes an Idempotency-Key: the
    first response, and the identical one a retry with the same key gets."""
    entry = responses(
        description,
        {
            "first": ("The first time this key is used", example),
            "replayed": (
                "A retry with the same key and request: the same body, with Idempotent-Replayed: true",
                example,
            ),
        },
    )
    entry["headers"] = {
        "Idempotent-Replayed": {
            "description": "`true` when this is the stored response to an earlier request with the same "
            "Idempotency-Key, replayed without doing anything again. Absent the first time.",
            "schema": {"type": "string", "enum": ["true"]},
        }
    }
    return entry
