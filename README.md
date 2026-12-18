# Stocktrail

Stocktrail is an inventory API for Nigerian community pharmacies. It keeps
each pharmacy's product catalogue, its stock in batches with expiry dates, its
customers, its sales and their returns. Every sale takes stock from the batch
that expires first (FEFO: first expired, first out), and never sells stock on
or after its expiry date.

It is built for pharmacy owners, managers and counter staff, and for the apps
and point-of-sale systems they use. There is no frontend yet: the API and its
Swagger docs (`/docs`) are the product.

Every pharmacy is a tenant. Every user belongs to exactly one pharmacy, and
the API always takes the pharmacy from the logged in user, never from the
request, so a pharmacy only ever sees its own data.

## Live demo

- **The API and its Swagger docs:** [LIVE-URL/docs](LIVE-URL/docs). Click
  **Authorize**, log in with one of the accounts below, and try any endpoint.
- **Health check:** [LIVE-URL/api/v1/health](LIVE-URL/api/v1/health)

The demo pharmacy is **Demo Community Pharmacy**, which is fictional, like
its staff, customers and suppliers. Log in as any of its three users to see
what each role can do:

| Role | Email | Password |
| --- | --- | --- |
| Owner | `owner@demo.stocktrail.example` | `DEMO-PASSWORD` |
| Manager | `manager@demo.stocktrail.example` | `DEMO-PASSWORD` |
| Staff | `staff@demo.stocktrail.example` | `DEMO-PASSWORD` |

Things to know:

- **The demo data is shared by every visitor, and it accumulates.** Sales,
  deliveries and returns you make stay there for the next visitor, because
  the stock ledger can't be edited or deleted. Please don't enter real
  personal details.
- **The demo accounts can't be locked.** Their passwords can't be changed or
  reset, and their roles and active status can't be changed (403
  `demo_account`), so one visitor can't lock everyone else out. Everything
  else works as normal, including adding users of your own.
- It runs on free hosting that sleeps after 15 minutes without traffic, so
  the first request can take about a minute.

Setting up a deployment like this one: [docs/DEPLOYMENT.md](docs/DEPLOYMENT.md).

## Features so far (Milestones 1 and 2, and the start of 3 and 6)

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
- **Viewing stock.** Every product shows its quantity on hand and how much of
  it can be sold today, and its batches are listed soonest expiry first with
  the days left until each one expires.
- **Selling.** Any user can sell. Each line takes stock from the batches that
  expire soonest, skipping expired stock; prices are copied onto the sale, and
  sales can't be changed. Two sales at the same moment can never sell the same
  units twice.
- **Returns.** Owners and managers take goods back against the sale they
  came from. The refund is the price paid, and the stock goes back into the
  batches it was sold from. A sale line can never be returned more times
  than it was sold, even by two returns at the same moment.
- **Safe retries.** Sales and returns carry an `Idempotency-Key`, so a request
  retried after a dropped connection gets the first answer back instead of
  selling or refunding twice.
- **Customers.** The people a pharmacy sells to, with contact details only.
- **Security.** Argon2 password hashing, the same 401 for every login or token
  failure, tokens that stop working after a password change, and strict
  separation between pharmacies, down to database keys that stop stock records
  from ever pointing at another pharmacy's product, supplier or user.
- **Conventions.** One error format and one paging format for every endpoint,
  and Swagger docs with examples on every endpoint.
- **Ready for production.** In production the API refuses to start with a
  placeholder login secret or an unencrypted database connection, logs JSON
  lines that never contain passwords, tokens or idempotency keys, and runs
  its migrations before serving. A repeatable command adds the demo pharmacy.
  See [docs/DEPLOYMENT.md](docs/DEPLOYMENT.md).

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
  "quantity_on_hand": 0,
  "quantity_sellable": 0
}
```

`quantity_on_hand` and `quantity_sellable` are 0 until you
[receive some stock](#receiving-stock).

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
| GET | `/customers` | everyone | The pharmacy's customers, paged. Filters: `q` (full name, phone or email), `is_active`. Sort: `full_name`, `created_at` |
| GET | `/customers/{id}` | everyone | One customer, archived or not |
| POST | `/customers` | everyone | Add a customer (full name, and optionally phone and email) |
| PATCH | `/customers/{id}` | owner, manager | Change any field; `is_active: false` archives, `true` restores |
| POST | `/sales` | everyone | Sell: 1 to 200 lines, each taken from stock soonest expiry first. Needs an [`Idempotency-Key`](#safe-retries-idempotency-keys) header |
| GET | `/sales` | everyone | Sales, newest first, paged; staff see only their own. Filters: `customer_id`, `sold_by`, `payment_method`, `from_date`, `to_date`. Sort: `sold_at` |
| GET | `/sales/{id}` | everyone | One sale with its lines, the batches they came from and how many have been returned; staff only their own |
| POST | `/sales/{id}/returns` | owner, manager | Take goods back from a sale: 1 to 200 lines, each naming a sale line. Needs an [`Idempotency-Key`](#safe-retries-idempotency-keys) header |
| GET | `/returns` | owner, manager | The pharmacy's returns, newest first, paged. Filters: `sale_id`, `from_date`, `to_date`. Sort: `returned_at` |
| GET | `/returns/{id}` | owner, manager | One return with its lines and the batches the stock went back into |
| GET | `/stock/movements` | owner, manager | The stock ledger, newest first, paged. Filters: `product_id`, `batch_id`, `movement_type`, `from_date`, `to_date`. Sort: `created_at` |

A user, product, supplier, customer, sale or return from another pharmacy is
always a 404, never a 403. No endpoint accepts a `pharmacy_id`. Nothing is ever
deleted, so there is no DELETE route.

## Roles

Every user has one role. The role is read from the database on every request
(never from the login token), so a change takes effect on the user's next
request.

| Role | Can do |
| --- | --- |
| `owner` | Everything, including managing the pharmacy's users (`/users`) |
| `manager` | Their own account, adding and changing products, suppliers and customers, receiving stock, seeing cost prices and the stock ledger, every sale, and processing and seeing returns |
| `staff` | Their own account; listing, reading and looking up products and suppliers, with quantities and batches; selling, and seeing their own sales and how much of them came back; listing, reading and adding customers. No access to cost prices, receipts, the ledger, returns or anyone else's sales |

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
- **`sellable`** says whether a sale can take from the batch today: it has
  stock left, and no expiry date or one after today. Products have the same
  idea as a total: `quantity_sellable` is the part of `quantity_on_hand` that
  can be sold today.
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

Sales take stock in exactly this order (see [Selling](#selling)). A batch
that has expired, or expires today, but still has stock is at the top with
`sellable: false`: it needs taking off the shelf, not selling.

### The stock ledger

Stocktrail doesn't store "how many are left" anywhere. Every change in stock is
a row in a ledger (`stock_movements`), and stock on hand is the sum of its rows:

| Movement | Quantity | When |
| --- | --- | --- |
| `received` | positive | A delivery arrived |
| `sold` | negative | Sold to a customer, linked to its sale line |
| `returned` | positive | A customer brought it back, linked to its return line |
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

## Selling

`POST /api/v1/sales` sells one or more products:

```json
{
  "customer_id": "…",
  "payment_method": "transfer",
  "lines": [
    {"product_id": "…paracetamol…", "quantity": 15},
    {"product_id": "…amoxicillin…", "quantity": 1}
  ]
}
```

`payment_method` is `cash`, `transfer` or `pos`. The customer is optional. The
seller is the logged in user and the time is the server's clock: neither can
be sent. Each product may appear once per sale. The request needs an
`Idempotency-Key` header: see [Safe retries](#safe-retries-idempotency-keys).

### How FEFO allocation works

Each line takes its stock from the product's **sellable** batches, in the
[FEFO order](#the-fefo-order): the soonest expiry first, then the oldest
received. A batch is sellable when it has stock left and its expiry date is
after today in `PHARMACY_TIMEZONE`. Stock is never sold on its expiry date or
after it. The line takes everything it can from the first batch, then moves
on to the next.

**A worked example.** On 17 December 2026 the pharmacy has four batches of
paracetamol:

| Batch | Expires | Left | Sellable? |
| --- | --- | --- | --- |
| PA2411 | 2026-12-10 | 6 | No: expired |
| PA2412 | 2026-12-17 | 4 | No: expires today |
| PA2503 | 2027-03-31 | 12 | Yes |
| PA2611 | 2028-11-30 | 50 | Yes |

`quantity_on_hand` is 72, and `quantity_sellable` is 62. A sale of 15 skips
the first two batches, takes all 12 from PA2503, and the other 3 from PA2611.
The response shows exactly that:

```json
"allocations": [
  {"batch_id": "…", "batch_number": "PA2503", "expiry_date": "2027-03-31", "quantity": 12},
  {"batch_id": "…", "batch_number": "PA2611", "expiry_date": "2028-11-30", "quantity": 3}
]
```

Each allocation is one `sold` movement in the ledger, linked to its sale line.
PA2503 is now empty, so it leaves the default (`in_stock=true`) batch list.

**Not enough stock.** If any line can't be filled from sellable stock, nothing
is sold, and the 409 lists every short line:

```json
{
  "error": {
    "code": "insufficient_stock",
    "message": "There isn't enough sellable stock for every line, so nothing was sold",
    "details": [
      {"field": "lines[0].quantity", "product_id": "…", "requested": 80, "available": 62}
    ]
  }
}
```

**Two sales at once.** Each sale locks its products' rows before it reads any
stock, so two sales of the same product run one after the other, and the
second sees what the first took. They can't both sell the last unit. The
products are always locked in id order, so two sales of the same products in
different orders can't each wait for the other (a deadlock).

### Why sales can't be changed

A sale records what happened at the counter: what left the shelf, at what
price, who sold it and how it was paid. The database refuses to change or
delete a sale or a sale line, as it does for the ledger. That keeps the sales
history, the stock figures and the takings in agreement, for audits too. The
price is copied onto the line when it is sold, so changing a product's price
later doesn't touch past sales. Goods that come back are a new record, a
[return](#returns), never an edit to the sale.

### Who sees what

- Everyone can sell, and sees each sale's prices and totals: what the customer
  paid. No sale response includes a cost price.
- Owners and managers see every sale in the pharmacy. Staff see only the
  sales they made; anyone else's sale is a 404 to them.
- Everyone can add and look up customers; only owners and managers can change
  or archive them.

### Customers

A customer has a full name, and optionally a phone number and email. That's
all: there is no notes field, because Stocktrail must not store medical or
prescription information. Two customers can have the same name. Customers are
archived (`is_active: false`), never deleted.

## Safe retries: idempotency keys

`POST /api/v1/sales` and `POST /api/v1/sales/{sale_id}/returns` need an
`Idempotency-Key` header. Generate a new UUID for each new sale or return, and
send the same one again only when retrying that same request.

**Why it matters: a retry story.** At the counter, Tunde sells 3 packs of
paracetamol. The till sends the sale with the key `0b6f2c9e-…`. Stocktrail
records it, but the shop's network drops before the answer gets back, so the
till shows an error. Tunde presses Retry, and the till sends the same request
with the same key.

- **Without a key**, the retry is just another sale: 6 packs come off the
  stock figures for the 3 that left the shelf, and the takings don't match the
  cash drawer.
- **With the key**, Stocktrail sees it has already done this request. It sends
  back the first response, the same sale with the same id, with the header
  `Idempotent-Replayed: true`, and sells nothing again. The till shows the
  sale as normal.

A refund retried the same way is just as safe: the customer is refunded once.

**The rules.**

- **Same key, same request:** the stored response is replayed byte for byte,
  with `Idempotent-Replayed: true`. The first response doesn't have that
  header. (Its exact text is kept in a `JSON` column, which, unlike `JSONB`,
  doesn't reorder keys.)
- **Same key, different request** (another body, another sale in the path, or
  the other endpoint): a 422 with the code `idempotency_key_reused`. Nothing
  is done. Use a new key for a new request.
- **Failed requests aren't stored.** A sale refused with a 409 (not enough
  stock) or a 422 saved nothing, its key included. Retrying with the same key
  runs it again, so once the stock arrives the retry goes through.
- **At the same moment:** if the retry arrives while the first attempt is
  still running, it waits for the first to finish, then gets its response.
  There is still exactly one sale.
- **Keys are per user.** Two users who happen to send the same key don't
  affect each other.
- A missing key, or one that isn't 1 to 100 printable characters, is a 400.

The key is saved in the same database transaction as the sale or return
itself, with the response to replay, so a sale can never be saved without
its key or a key without its sale.

## Returns

`POST /api/v1/sales/{sale_id}/returns` takes goods back from a sale. Owners and
managers only: staff get a 403. Each line names a line of the sale, by the
`id` shown in the sale's `lines`, and how many came back:

```json
{
  "reason": "Bought too many; the packs are unopened",
  "lines": [{"sale_line_id": "…", "quantity": 4}]
}
```

- **How many.** A line can return up to what it sold minus what has already
  come back. Each sale line shows that as `quantity_returned`. Asking for more
  is a 422 naming the line and how many can still come back, for example
  `Only 11 can still be returned: 15 sold, 4 already returned`. A line from
  another sale, or the same line twice, is also a 422. A sale from another
  pharmacy is a 404.
- **The refund** is the quantity times the price the customer paid, copied
  from the sale line, even if the product's price has changed since. The
  return's `refund_total_kobo` is the sum of its lines.
- **Everything or nothing.** Every problem is reported together, and nothing
  is saved unless the whole return is fine.
- **Can't be changed.** Like sales, the database refuses to change or delete
  a return or a return line.

### Where returned stock goes

Stock goes back into the batches the sale took it from, starting with the
batch it took from **last**, and never more into a batch than was sold from it
minus what has already gone back to it. Each batch it goes into is one
`returned` movement in the ledger, linked to its return line.

Following the [selling example](#how-fefo-allocation-works): the sale of 15
took 12 from PA2503 and then 3 from PA2611. A return of 4 puts 3 back into
PA2611 and 1 into PA2503. A later return of 2 goes into PA2503, because
nothing more from PA2611 is still out.

The stock goes back even if its batch has expired since the sale. It then
counts in `quantity_on_hand`, because it is on the shelf, but not in
`quantity_sellable`, so it can't be sold again.

**Damaged returns.** For now everything that comes back goes into stock. A
damaged item has to be taken out with a write-off, which arrives in
Milestone 4.

**Two returns at once.** A return locks its sale's row before it reads what has
already come back, so two returns of the same sale run one after the other.
Two returns of 10 from a line that sold 15 can't both go through: the second
sees the first and is refused.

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
| 400 | `bad_request` (including a missing or invalid `Idempotency-Key`) |
| 401 | `not_authenticated` |
| 403 | `forbidden`, or `demo_account` for a change to a shared demo account (see [Live demo](#live-demo)) |
| 404 | `not_found` |
| 405 | `method_not_allowed` |
| 409 | `conflict`, or `insufficient_stock` for a sale that can't be filled |
| 422 | `validation_error` (`details` lists each problem; submitted values are never echoed), or `idempotency_key_reused` |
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
migrations.

To fill your local database with the demo pharmacy (it only adds what's
missing, so it's safe to run again):

```sh
DEMO_PASSWORD='choose-a-password' docker compose run --rm -e DEMO_PASSWORD api python -m app.scripts.seed_demo
``` CI runs lint, the migrations, the tests, a commit message check and
a gitleaks secret scan on every pull request and every push to `main`.

## Roadmap

| Milestone | What it adds |
| --- | --- |
| 1. Foundation (done) | Accounts, roles, users, the product catalogue and barcodes |
| 2. Stock in (done) | Suppliers and selling units, receiving stock in batches with batch numbers, expiry dates and costs, stock levels, batches by expiry and the stock ledger |
| 3. Stock out with FEFO (in progress) | Customers and selling, always taking from the batch that expires first, safe retries and returns (done); dispensing to come |
| 4. Expiry and adjustments | Expiry alerts, writing off expired or damaged stock (including damaged returns), and stock counts |
| 5. Reports and hardening | Stock value, sales and reorder reports, rate limiting and audit logs |
| 6. Demo and launch (in progress) | A demo pharmacy, production settings and deployment files (done); the launch itself to come |
