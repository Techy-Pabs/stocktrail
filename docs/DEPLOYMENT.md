# Deploying Stocktrail on Render and Neon

Stocktrail runs as a Docker web service on [Render](https://render.com), with
its PostgreSQL database on [Neon](https://neon.tech). Both have free tiers.
Docker Compose is only for local development: in production the API runs on
its own and connects to Neon over the internet.

The steps, in order:

1. [Create the database on Neon](#1-create-the-database-on-neon)
2. [Create the web service on Render](#2-create-the-web-service-on-render)
3. [Check it's running](#3-check-its-running)
4. [Add the demo pharmacy, once](#4-add-the-demo-pharmacy-once)

Then: [deploying changes](#deploying-changes), [rolling back a bad
deploy](#rolling-back-a-bad-deploy) and [free tier
behaviour](#free-tier-behaviour).

## How the production container starts

The `Dockerfile`'s default target is the production image. It runs as a
non-root user, and when it starts it runs `scripts/start.sh`, which:

1. applies the database migrations with `alembic upgrade head`, and stops the
   container if they fail, so the API never runs against a database that
   didn't migrate;
2. starts uvicorn on `0.0.0.0`, on the port in `PORT` (Render sets it; it
   defaults to `8000`), with `--no-proxy-headers` and `--no-access-log` (the
   app logs each request itself, without the query string).

Running migrations on every start means no separate migration step, which
matters because Render's free tier has no pre-deploy command or shell.

## 1. Create the database on Neon

1. Sign in to Neon and create a project. Choose **PostgreSQL 16** (the version
   used locally and in CI) and the region closest to your Render region.
2. On the project dashboard, open **Connect**.
3. **Turn connection pooling off**, then copy the connection string. This is
   the **direct** connection string: its host name does **not** contain
   `-pooler`.

It looks like this:

```
postgresql://USER:PASSWORD@ep-example-123456.REGION.aws.neon.tech/neondb?sslmode=require&channel_binding=require
```

Use it exactly as Neon gives it. The app switches `postgresql://` to the
psycopg driver itself, and keeps `sslmode=require` and
`channel_binding=require`, so the connection is encrypted.

### Why the direct connection, not the pooled one

Selling depends on each database connection keeping its own settings: every
connection the API opens is set to the READ COMMITTED isolation level, and
two sales at the same moment rely on that (with row locks) to never sell the
same units twice. Neon's pooled connections (the `-pooler` host) run through
PgBouncer in transaction mode, where one server connection is shared between
many clients' sessions, so session settings don't reliably stay with the
connection that set them. Migrations also need the direct connection.

If the host does contain `-pooler`, the API still starts but logs a warning
at startup:

```
DATABASE_URL points at Neon's connection pooler (the host contains -pooler). Use the DIRECT connection string ...
```

Treat that warning as a mistake to fix: replace `DATABASE_URL` with the
direct string.

## 2. Create the web service on Render

1. In Render, choose **New**, then **Web Service**, and connect the GitHub
   repository `Techy-Pabs/stocktrail`.
2. Branch: `main`.
3. Language: **Docker**. Render finds the `Dockerfile` in the project root and
   builds its production image. Leave the Docker command empty: the image
   already starts with `scripts/start.sh`.
4. Instance type: **Free**.
5. Under **Advanced**, set the **Health Check Path** to `/api/v1/health`. It
   answers 200 only when the API can reach its database, and 503 otherwise.
6. Add the environment variables below, then **Create Web Service**.

The first deploy builds the image, runs every migration against the empty
Neon database (creating the tables), then starts the API. After that, every
push to `main` builds and deploys again.

### Environment variables

| Variable | Required | What it's for, and what to set |
| --- | --- | --- |
| `ENVIRONMENT` | Yes | `production`. Turns on the startup checks below and JSON logs. |
| `DATABASE_URL` | Yes | The **direct** Neon connection string from step 1, unchanged. Must contain `sslmode=require` (Neon's does). |
| `JWT_SECRET_KEY` | Yes | Signs login tokens. A new random value, at least 32 characters, never your local one. Generate it with `python3 -c "import secrets; print(secrets.token_urlsafe(64))"`. Changing it later logs everyone out. |
| `DEMO_ACCOUNT_EMAILS` | For the demo | `owner@demo.stocktrail.example,manager@demo.stocktrail.example,staff@demo.stocktrail.example`. Nobody can change these accounts' passwords, reset them, or change their role or active status, so one visitor can't lock the others out. |
| `PHARMACY_TIMEZONE` | No | Decides what "today" is for expiry dates. Defaults to `Africa/Lagos`. |
| `JWT_EXPIRE_MINUTES` | No | How long a login lasts. Defaults to `30`. |

Not needed on Render:

- `DEMO_PASSWORD` is only read by the seed command in step 4, which runs on
  your own machine. Don't add it to Render.
- `POSTGRES_USER`, `POSTGRES_PASSWORD` and `POSTGRES_DB` only configure the
  local database container.
- `PORT` is set by Render.

### What production refuses

With `ENVIRONMENT=production`, the API refuses to start (the deploy fails and
the log says why, without showing the values) if:

- `JWT_SECRET_KEY` is shorter than 32 characters, or looks like a placeholder
  (for example the `replace-with-...` value from `.env.example`, or anything
  containing `change`, `example` or `placeholder`);
- `DATABASE_URL` has no `sslmode=require` (or the stricter `verify-ca` or
  `verify-full`), so the connection wouldn't be encrypted.

The Swagger docs at `/docs` stay on in production: they are the demo.

### Logs

In production every log line is one JSON object, at INFO level, for example:

```json
{"time": "2026-12-18T09:15:02.481+00:00", "level": "INFO", "logger": "app.requests", "message": "POST /api/v1/sales 201", "method": "POST", "path": "/api/v1/sales", "status": 201, "duration_ms": 38.2}
```

Requests are logged as method, path, status and time only: never headers
(tokens, `Idempotency-Key`), query strings or bodies (passwords). Database
errors leave out the values being saved, and every line passes through a
filter that masks anything shaped like a token, a password hash, or a
password, secret, token or `Idempotency-Key` value.

## 3. Check it's running

When the deploy is live, open:

- `https://YOUR-SERVICE.onrender.com/api/v1/health`: should show
  `{"status": "ok", "database": "ok"}`;
- `https://YOUR-SERVICE.onrender.com/docs`: the Swagger docs.

## 4. Add the demo pharmacy, once

`python -m app.scripts.seed_demo` creates the fictional **Demo Community
Pharmacy**: three demo logins (owner, manager and staff), three suppliers,
16 products with in-store barcodes, deliveries with varied expiry dates (one
batch expiring within 30 days and one already expired), four customers, six
sales across cash, transfer and POS, and one return.

It only adds what's missing, so running it again is safe: the second run
prints `nothing added`.

Render's free tier has no shell, so run it from your own machine against
Neon, in the project folder. The connection string and the demo password must
not end up in a file or your shell history, so read them without displaying
them and pass them through as variables:

```bash
# 1. Make sure your local image has the latest code
docker compose build api

# 2. Paste the Neon DIRECT connection string, press Enter. Nothing is shown.
read -rs NEON_URL

# 3. Type the password the three demo accounts should have (8 to 128
#    characters), press Enter. Nothing is shown.
read -rs DEMO_PASSWORD

# 4. Run the seed against Neon. "-e NAME" with no value copies the variable
#    from your shell, so neither value appears in the command line.
DATABASE_URL="$NEON_URL" DEMO_PASSWORD="$DEMO_PASSWORD" \
    docker compose run --rm --no-deps -e DATABASE_URL -e DEMO_PASSWORD api \
    python -m app.scripts.seed_demo

# 5. Forget both
unset NEON_URL DEMO_PASSWORD
```

It first prints `Database: ep-....neon.tech/neondb`: check that's your Neon
host. It never prints the password. Then put the three logins and the
password in the README's "Live demo" section. (The password is meant to be
public: it's the demo's.)

The demo data is shared by every visitor, and their sales, receipts and
returns accumulate: the ledger can't be edited or deleted, by design. To start
the demo afresh, empty the database in Neon's SQL editor with
`DROP SCHEMA public CASCADE; CREATE SCHEMA public;` (this deletes everything),
restart the service in Render so it migrates the empty database, then run the
seed again.

## Deploying changes

Merge a pull request into `main`. Render builds the new image, and on start
it runs any new migrations, then serves. If the health check doesn't pass,
Render keeps the previous deploy running.

## Rolling back a bad deploy

**If the bad deploy added no migration** (the usual case):

1. In Render, open the service, then **Events**.
2. Find the last good deploy and choose **Rollback** (Render may call it
   **Rollback to this deploy**). Render runs that deploy's image again.
3. Then fix the problem with a new pull request, or revert the bad one on
   GitHub, so the next push to `main` doesn't bring it back. After a
   rollback, check **Settings** that auto-deploy is still on: Render may
   turn it off so the rollback isn't immediately replaced.

**If the bad deploy also added a migration**, the database is now ahead of
the older code. The older image's `alembic upgrade head` won't recognise the
newer revision and the rollback won't start. Either:

- **fix forward** (preferred): make a new pull request that fixes the
  problem, and merge it; or
- **step the database back first**, with the new code, from your own machine:
  find the revision before the bad one in `alembic/versions/` (its
  `down_revision`), then run, with the Neon string read as in step 4,

  ```bash
  DATABASE_URL="$NEON_URL" docker compose run --rm --no-deps -e DATABASE_URL api \
      alembic downgrade PREVIOUS_REVISION
  ```

  and then roll back in Render as above.

Downgrades that would delete stock receipts, batches, the stock ledger,
sales or returns refuse to run while those tables have rows, because those
are records the pharmacy must keep. Downgrading this release's only
migration (`b1cc802f77b7`, the ledger index) just drops an index and loses
nothing.

As a last resort, Neon can restore the database to a moment before the bad
deploy (point-in-time restore, from the Neon console). The free plan only
keeps a short history, so do this soon after the problem.

## Free tier behaviour

- **Cold starts.** A free Render service sleeps after 15 minutes without
  requests. The next request wakes it, which takes about a minute (it also
  runs `alembic upgrade head`, which is quick when there's nothing to do).
- **Idle database.** Neon's free tier pauses the database when idle and
  resumes it on the next query, a short delay. Connections Neon closed while
  idle are detected and replaced (SQLAlchemy's `pool_pre_ping`), so they
  don't cause errors.
