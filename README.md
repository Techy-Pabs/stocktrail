# Stocktrail

Stocktrail is an inventory API for Nigerian community pharmacies. It keeps
each pharmacy's product catalogue and its stock in batches with expiry dates,
listed soonest expiry first, so the batch that expires first can be used first
(FEFO: first expired, first out).

It is built for pharmacy owners, managers and counter staff, and for the apps
and point-of-sale systems they use. There is no frontend yet: the API and its
Swagger docs (`/docs`) are the product.

Every pharmacy is a tenant. Every user belongs to exactly one pharmacy, and
the API always takes the pharmacy from the logged in user, never from the
request, so a pharmacy only ever sees its own data.

## Features so far (Milestones 1 and 2)

- **Pharmacies and accounts.** Registering creates a pharmacy and its owner in
  one step. Log in with email and password to get a token (JWT).
- **Users and roles.** Owners add users as owner, manager or staff, change
  their roles, deactivate them and reset their passwords.
- **Product catalogue.** Products with name, generic name, strength, form,
  selling unit (pack, bottle, tube...), barcode, reorder level and selling
  price, with search, filters, sorting and paging. Products are archived,
  never deleted.
- **Suppliers.** The companies a pharmacy buys from, with phone, email and
  address. A name is unique within a pharmacy, ignoring case. Archived, never
  deleted.
- **Barcodes.** EAN-13, UPC-A and EAN-8, with the check digit verified, and
  lookup by scanning.
- **Receiving stock.** A delivery is recorded as one receipt with up to 200
  lines. Each line becomes a batch with its own batch number, expiry date and
  unit cost, saved all together or not at all.
- **Stock ledger.** Every change in stock is a row the database refuses to
  edit or delete, and quantities are always added up from it. Owners and
  managers can search it by product, batch, type and date.
- **Viewing stock.** Every product shows its quantity on hand, and its batches
  are listed soonest expiry first with the days left until each one expires.
- **Security.** Argon2 password hashing, the same 401 for every login or token
  failure, tokens that stop working after a password change, and strict
  separation between pharmacies, down to database keys that stop stock records
  from ever pointing at another pharmacy's product, supplier or user.
- **Conventions.** One error format and one paging format for every endpoint,
  and Swagger docs with examples on every endpoint.

## Quick start

Needs Docker.

```sh
git config core.hooksPath .githooks   # once per clone: turns on the commit message guard
cp .env.example .env                  # then replace the placeholder values
docker compose up --build             # API on http://localhost:8002, Swagger at /docs
```

The database is on `localhost:5434` from your machine. Both ports are chosen
so ShopAssist (API 8000, database 5432) and Pinpage (API 8001, database 5433)
can run at the same time.

## A short walkthrough with curl

With the API running, register a pharmacy, log in, add a product and find it
by its barcode. (The barcodes in this README and in the docs are made up, from
the in-store range starting with 2 that GS1 reserves for codes a shop prints
itself, so they never match a real product.)

```sh
BASE=http://localhost:8002/api/v1

# 1. Register a pharmacy and its owner
curl -s -X POST "$BASE/auth/register" -H "Content-Type: application/json" \
  -d '{"pharmacy_name": "Yaba Community Pharmacy", "full_name": "Adaeze Okafor",
       "email": "adaeze@example.com", "password": "a-long-passphrase"}'

# 2. Log in and keep the token
TOKEN=$(curl -s -X POST "$BASE/auth/login" -H "Content-Type: application/json" \
  -d '{"email": "adaeze@example.com", "password": "a-long-passphrase"}' \
  | python3 -c 'import json, sys; print(json.load(sys.stdin)["access_token"])')

# 3. Add a product (the price is in kobo: 50000 kobo is 500 naira)
curl -s -X POST "$BASE/products" -H "Authorization: Bearer $TOKEN" -H "Content-Type: application/json" \
  -d '{"name": "Paracetamol 500 mg Tablets", "generic_name": "Paracetamol", "strength": "500 mg",
       "form": "tablet", "unit": "pack", "barcode": "2012345678903", "reorder_level": 20,
       "selling_price_kobo": 50000}'

# 4. Look it up by scanning its barcode
curl -s "$BASE/products/barcode/2012345678903" -H "Authorization: Bearer $TOKEN"
```

Step 4 returns the product:

```json
{
  "id": "…",
  "name": "Paracetamol 500 mg Tablets",
  "generic_name": "Paracetamol",
  "strength": "500 mg",
  "form": "tablet",
  "unit": "pack",
  "barcode": "2012345678903",
  "reorder_level": 20,
  "selling_price_kobo": 50000,
  "is_active": true,
  "created_at": "2026-11-14T09:30:00Z",
  "updated_at": "2026-11-14T09:30:00Z",
  "quantity_on_hand": 0
}
```

`quantity_on_hand` is 0 until you [receive some stock](#receiving-stock).

## Endpoints

All routes are under `/api/v1`. In Swagger (`/docs`), log in, then paste the
token into **Authorize**.

| Method | Path | Who | What it does |
| --- | --- | --- | --- |
| GET | `/health` | anyone | API status and whether the database is reachable (503 if not) |
| POST | `/auth/register` | anyone | Creates a pharmacy and its owner together |
| POST | `/auth/login` | anyone | Returns a JWT |
| GET | `/me` | logged in | The logged in user and their pharmacy |
| PATCH | `/me/password` | logged in | Change your password (needs the current one). Returns a new token; every older token stops working |
| GET | `/users` | owner | The pharmacy's users, paged. Filters: `role`, `is_active`, `q` (name or email). Sort: `full_name`, `email`, `created_at` |
| POST | `/users` | owner | Add a user (email, full name, role, starting password) |
| GET | `/users/{id}` | owner | One user |
| PATCH | `/users/{id}` | owner | Change full name, role or active flag |
| POST | `/users/{id}/reset-password` | owner | Set a new starting password for another user; their old tokens stop working. Your own id is a 400: use `/me/password` |
| GET | `/products` | everyone | The pharmacy's products with their quantity on hand, paged. Filters: `q` (name or generic name), `form`, `is_active`. Sort: `name`, `created_at`, `selling_price_kobo` |
| GET | `/products/{id}` | everyone | One product, archived or not |
| GET | `/products/barcode/{code}` | everyone | Find a product by barcode, archived included |
| GET | `/products/{id}/batches` | everyone | A product's batches, soonest expiry first, paged. Filter: `in_stock` (default `true`). Cost prices for owners and managers only |
| POST | `/products` | owner, manager | Add a product |
| PATCH | `/products/{id}` | owner, manager | Change any field; `is_active: false` archives, `true` restores |
| GET | `/suppliers` | everyone | The pharmacy's suppliers, paged. Filters: `q` (name), `is_active`. Sort: `name`, `created_at` |
| GET | `/suppliers/{id}` | everyone | One supplier, archived or not |
| POST | `/suppliers` | owner, manager | Add a supplier (name unique in your pharmacy, ignoring case) |
| PATCH | `/suppliers/{id}` | owner, manager | Change any field; `is_active: false` archives, `true` restores |
| POST | `/stock/receipts` | owner, manager | Receive a delivery: 1 to 200 lines, each becoming a batch |
| GET | `/stock/receipts` | owner, manager | The pharmacy's receipts, newest first, paged. Filters: `supplier_id`, `received_from`, `received_to`. Sort: `received_at` |
| GET | `/stock/receipts/{id}` | owner, manager | One receipt with its lines and costs |
| GET | `/stock/movements` | owner, manager | The stock ledger, newest first, paged. Filters: `product_id`, `batch_id`, `movement_type`, `from_date`, `to_date`. Sort: `created_at` |

A user, product or supplier from another pharmacy is always a 404, never a
403. No endpoint accepts a `pharmacy_id`. Users, products and suppliers are
never deleted, so there is no DELETE route.

## Roles

Every user has one role. The role is read from the database on every request
(never from the login token), so a change takes effect on the user's next
request.

| Role | Can do |
| --- | --- |
| `owner` | Everything, including managing the pharmacy's users (`/users`) |
| `manager` | Their own account, adding and changing products and suppliers, receiving stock, and seeing cost prices and the stock ledger |
| `staff` | Their own account, and listing, reading and looking up products and suppliers, with quantities and batches. No access to cost prices, receipts or the ledger |

A pharmacy always keeps at least one active owner: the last one can't be
demoted or deactivated (409). Users are never deleted, only deactivated, and a
deactivated user is logged out on their next request. An owner can reset any
other user's password, including another owner's, but changes their own only
through `/me/password` with their current password.

## Money

Money is always a whole number of **kobo** (100 kobo is 1 naira), never a
decimal. `selling_price_kobo: 185000` is 1,850 naira. A price sent as a
decimal, a string or a negative number is a 422.

## Barcodes

A barcode is checked the same way when a product is saved and when it is
looked up:

1. Spaces are removed (also tabs and newlines a scanner may add).
2. Only the digits 0 to 9 are allowed.
3. It must be 13 digits (EAN-13), 12 (UPC-A) or 8 (EAN-8).
4. The last digit, the check digit, must match the others. If it doesn't, the
   error says what it should be, to help spot a typo:
   `The check digit (the last digit) is wrong: it should be 3, not 4.`

**UPC-A is stored as EAN-13.** A 12 digit UPC-A is the same product as the 13
digit EAN-13 made by putting a 0 in front of it, so Stocktrail stores it that
way: `212345678909` is saved as `0212345678909`. Scanning either form finds
the product, and the two count as the same barcode.

**How the check digit works.** Starting from the right-hand end of the digits
(without the check digit), multiply them by 3, 1, 3, 1 and so on, and add the
results. The check digit is what brings that total up to the next multiple of
10. For `201234567890` the total is 87, so the check digit is 3 and the full
barcode is `2012345678903`. The code, with a worked example, is in
[app/core/barcodes.py](app/core/barcodes.py).

A barcode is unique within a pharmacy (a duplicate is a 409), but two
pharmacies can stock the same product with the same barcode.

## Receiving stock

`POST /api/v1/stock/receipts` records a delivery. Each line is one batch of one
product:

```json
{
  "supplier_id": "…",
  "reference": "INV-2026-0418",
  "lines": [
    {"product_id": "…", "batch_number": "PA2611", "expiry_date": "2028-11-30", "quantity": 50, "unit_cost_kobo": 35000},
    {"product_id": "…", "batch_number": "AM2609", "expiry_date": "2027-09-30", "quantity": 24, "unit_cost_kobo": 120000}
  ]
}
```

- **All or nothing.** The receipt, its batches and their stock are saved in one
  transaction. If any line has a problem, nothing is saved, and the error names
  the line, counting from 0: `lines[1].expiry_date`.
- **Expiry.** Stock that has already expired, or expires today, can't be
  received. "Today" is the date in `PHARMACY_TIMEZONE` (Africa/Lagos by
  default). Leave `expiry_date` out for products that don't expire.
- **`received_at`** defaults to now and can't be in the future.
- The supplier is optional. It and every product must be active and in your
  pharmacy; another pharmacy's product gets the same "Product not found" error
  as one that doesn't exist.

**Who sees cost prices.** Only owners and managers. Receipts show what the
pharmacy paid, so staff get a 403 on every receipt route. A product's batches
are open to everyone, but `unit_cost_kobo` is left out of the response for
staff. Everything else staff can see only has the selling price.

## Viewing stock

**How much is there?** Every product response has `quantity_on_hand`: the units
in stock now, across all its batches. It counts everything on the shelf,
including stock that has expired but hasn't been written off.

**Which batches?** `GET /api/v1/products/{id}/batches` lists them:

```json
{
  "items": [
    {"id": "…", "batch_number": "PA2503", "expiry_date": "2027-03-31", "days_until_expiry": 105,
     "quantity_left": 12, "received_at": "2026-11-14T09:30:00Z", "receipt_id": "…", "unit_cost_kobo": 34000},
    {"id": "…", "batch_number": "PA2611", "expiry_date": "2028-11-30", "days_until_expiry": 715,
     "quantity_left": 50, "received_at": "2026-12-16T10:15:00Z", "receipt_id": "…", "unit_cost_kobo": 35000}
  ],
  "total": 2,
  "limit": 20,
  "offset": 0
}
```

- **`days_until_expiry`** counts from today in `PHARMACY_TIMEZONE`: 0 on the
  expiry date itself, negative after it, and null if the batch doesn't expire.
- **`in_stock`** is `true` by default, which hides empty batches. Send
  `in_stock=false` to see every batch ever received.
- **`unit_cost_kobo`** is only there for owners and managers.

### The FEFO order

FEFO means first expired, first out: use up the batch that expires soonest, so
less stock expires on the shelf. Batches are always listed in that order:

1. The soonest expiry date first.
2. Batches that don't expire come last.
3. With the same expiry date, the one received first.
4. If those are equal too, by id, so the order never changes between requests.

For counter staff, the first batch on the list that hasn't expired is the one
to take from. Milestone 3 will sell from batches in this same order. A batch
that has expired but still has stock is at the top with a negative
`days_until_expiry`: it needs taking off the shelf, not selling.

### The stock ledger

Stocktrail doesn't store "how many are left" anywhere. Every change in stock is
a row in a ledger (`stock_movements`), and stock on hand is the sum of its rows:

| Movement | Quantity | When |
| --- | --- | --- |
| `received` | positive | A delivery arrived |
| `sold` | negative | Sold to a customer (later slice) |
| `returned` | positive | A customer brought it back (later slice) |
| `adjusted` | either | A correction after a count (later slice) |
| `written_off` | negative | Expired, damaged or lost (later slice) |

**Why it is append only.** The database itself refuses to change or delete a
receipt, a batch or a movement, even if a bug or a person with database access
tries with an ordinary UPDATE or DELETE. A mistake is fixed by adding a new
movement, so the history always shows what happened, when, and who recorded
it, and the stock figure can always be explained row by row.

**Reading it.** `GET /api/v1/stock/movements` shows the ledger to owners and
managers (staff get a 403), newest first, or oldest first with
`sort=created_at`. Each row has the product, batch, quantity, type, reason,
receipt, and who recorded it. Filter by `product_id`, `batch_id`,
`movement_type`, and `from_date` and `to_date`. Both dates are whole days in
`PHARMACY_TIMEZONE`, and `to_date` is included. For example, everything that
happened to one product in December:

`GET /api/v1/stock/movements?product_id=…&from_date=2026-12-01&to_date=2026-12-31`

## Errors

Every error, from every endpoint, has the same shape:

```json
{
  "error": {
    "code": "validation_error",
    "message": "The request contains invalid data",
    "details": [
      {"location": "body", "field": "barcode", "message": "The check digit (the last digit) is wrong: it should be 3, not 4. Check the barcode for a mistyped or swapped digit."}
    ]
  }
}
```

| Status | `code` |
| --- | --- |
| 400 | `bad_request` |
| 401 | `not_authenticated` |
| 403 | `forbidden` |
| 404 | `not_found` |
| 405 | `method_not_allowed` |
| 409 | `conflict` |
| 422 | `validation_error` (`details` lists each problem; submitted values are never echoed) |
| 500 | `internal_error` (generic message; the real error is only in the server log) |
| 503 | `service_unavailable` (health check: database unreachable) |

## Paging and sorting

List endpoints take `limit` (1 to 100, default 20), `offset` (0 or more,
default 0) and `sort` (one of the endpoint's sort fields; a leading `-` sorts
descending). Values out of range, or an unknown sort field, are a 422. Rows
with equal sort values are ordered by id, so pages never skip or repeat a row.

`GET /api/v1/products?limit=2&offset=0&sort=-selling_price_kobo`

```json
{
  "items": [
    {"id": "…", "name": "Amoxicillin 250 mg/5 ml Suspension, 100 ml", "selling_price_kobo": 185000, "…": "…"},
    {"id": "…", "name": "Paracetamol 500 mg Tablets", "selling_price_kobo": 50000, "…": "…"}
  ],
  "total": 2,
  "limit": 2,
  "offset": 0
}
```

`total` counts every matching row, not just this page.

## Tests and lint

```sh
docker compose run --rm --build tests                       # full test suite
docker compose run --rm --build tests ruff check .          # lint
docker compose run --rm --build tests ruff format --check . # formatting
```

The tests use a separate `stocktrail_test` database, built by running the real
migrations. CI runs lint, the migrations, the tests, a commit message check and
a gitleaks secret scan on every pull request and every push to `main`.

## Roadmap

| Milestone | What it adds |
| --- | --- |
| 1. Foundation (done) | Accounts, roles, users, the product catalogue and barcodes |
| 2. Stock in (done) | Suppliers and selling units, receiving stock in batches with batch numbers, expiry dates and costs, stock levels, batches by expiry and the stock ledger |
| 3. Stock out with FEFO | Selling and dispensing, always taking from the batch that expires first |
| 4. Expiry and adjustments | Expiry alerts, writing off expired or damaged stock, and stock counts |
| 5. Reports and hardening | Stock value, sales and reorder reports, rate limiting and audit logs |
| 6. Demo and launch | A demo pharmacy, deployment and launch |
