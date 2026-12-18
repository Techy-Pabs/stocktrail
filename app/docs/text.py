"""The API description and tag descriptions shown at the top of /docs."""

API_DESCRIPTION = """
**Stocktrail** is an inventory API for Nigerian community pharmacies.

It keeps each pharmacy's product catalogue and its stock in batches with expiry
dates, listed soonest expiry first, so the batch that expires first can be used
first. It is built for pharmacy owners, managers and counter staff, and for
the apps and point-of-sale systems they use.

**Getting started**

1. `POST /api/v1/auth/register` creates your pharmacy and its owner account.
2. `POST /api/v1/auth/login` returns a token. Click **Authorize** above and paste it in.
3. Add products with `POST /api/v1/products`, and find them by scanning a barcode
   with `GET /api/v1/products/barcode/{code}`.
4. Receive a delivery with `POST /api/v1/stock/receipts`, then see what is in stock
   with `GET /api/v1/products` and `GET /api/v1/products/{product_id}/batches`.
5. Sell with `POST /api/v1/sales`: stock is taken from the batch that expires first.
6. Take goods back with `POST /api/v1/sales/{sale_id}/returns`: the stock goes back
   into the batches it was sold from, and the refund is the price paid.

**Conventions**

- Every pharmacy only ever sees its own data. The pharmacy always comes from
  the logged in user, never from the request.
- Money is always whole **kobo** (100 kobo = 1 naira), never a decimal.
- Lists take `limit`, `offset` and `sort`, and return `items` and `total`.
- Every error has the same shape: `{"error": {"code", "message", "details"}}`.
- Sales and returns need an `Idempotency-Key` header: generate a new UUID for each
  new sale or return, and send the same one again only to retry that request. A
  retry of a request that went through gets the first response back, with
  `Idempotent-Replayed: true`, instead of selling or refunding twice.
"""

TAGS = [
    {
        "name": "auth",
        "description": "Register a pharmacy with its owner, and log in to get a token.",
    },
    {
        "name": "me",
        "description": "The logged in user: their details, pharmacy and password.",
    },
    {
        "name": "users",
        "description": "**Owners only.** Add, list, update and deactivate the pharmacy's users, "
        "and reset other users' passwords. Users are never deleted, and the last active owner "
        "can't be demoted or deactivated.",
    },
    {
        "name": "products",
        "description": "The pharmacy's product catalogue, with the quantity on hand and the batches of "
        "each product. Everyone can list, read and look up products by barcode and see their "
        "batches; **owners and managers** can add and change products, and also see what each "
        "batch cost. Products are archived (`is_active: false`), never deleted. Barcodes are "
        "EAN-13, UPC-A or EAN-8 with a valid check digit; a UPC-A is stored as the EAN-13 it "
        "equals (a leading 0 added).",
    },
    {
        "name": "suppliers",
        "description": "The companies your pharmacy buys stock from. Everyone can list and read "
        "suppliers; **owners and managers** can add and change them. A name is unique in your "
        "pharmacy ignoring case. Suppliers are archived (`is_active: false`), never deleted.",
    },
    {
        "name": "stock",
        "description": "Receiving deliveries, and the ledger of every change in stock. **Owners and "
        "managers only**: receipts show cost prices, and the ledger shows who recorded what. Each "
        "receipt line becomes a batch with its own batch number, expiry date and unit cost, and "
        "its quantity goes into the stock ledger. The ledger can only be added to: "
        "nothing in it is ever changed or deleted, so a mistake is corrected by a new movement.",
    },
    {
        "name": "customers",
        "description": "The people your pharmacy sells to. Everyone can list, read and add "
        "customers; **owners and managers** can change and archive them. Contact details only: "
        "Stocktrail doesn't store medical or prescription information. Customers are archived "
        "(`is_active: false`), never deleted.",
    },
    {
        "name": "sales",
        "description": "Selling. Everyone can sell; owners and managers see every sale, staff only "
        "their own. Each line takes stock from the batches that expire soonest (first expired, "
        "first out), never from a batch on or after its expiry date. Prices are copied onto the "
        "sale, and sales can't be changed or deleted. Each sale line shows how many have been "
        "returned. Selling needs an `Idempotency-Key` header (see Conventions above).",
    },
    {
        "name": "returns",
        "description": "Goods a customer brings back. **Owners and managers only.** A return names "
        "lines of one sale and how many came back, never more than was sold minus what has already "
        "been returned. The refund is the price paid on the sale, and the stock goes back into the "
        "batches the sale took it from, the last one taken first. Returns can't be changed or "
        "deleted, and need an `Idempotency-Key` header (see Conventions above).",
    },
    {
        "name": "health",
        "description": "Whether the API is running and can reach its database.",
    },
]
