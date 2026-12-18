"""add idempotency keys, sale returns and return lines

Revision ID: 701ea86274db
Revises: 5c8e2a91f0d3
Create Date: 2026-12-17

Slice H (Milestone 3): safe retries, and customers bringing things back.

- idempotency_keys: one row per Idempotency-Key a user has sent with a
  successful request, holding the response it got. A retry with the same key
  gets that stored response back instead of selling (or refunding) twice.
  NOT immutable: the row is inserted at the start of the request's
  transaction and its response filled in just before the commit.
- sale_returns: one return of goods from one sale, and the money refunded.
  Never changed or deleted.
- return_lines: how much of one sale line came back, and its refund. Never
  changed or deleted.
- stock_movements.return_line_id: which return line a "returned" movement
  was for. A return line that puts stock back into two batches has two
  returned movements, one per batch.

Money totals are BIGINTs, as in the sales migration (see its docstring).
Composite foreign keys keep every reference inside one pharmacy, as in the
stock migration (see its docstring for how they work).
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision: str = "701ea86274db"
down_revision: str | Sequence[str] | None = "5c8e2a91f0d3"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # --- idempotency_keys -------------------------------------------------------------
    op.create_table(
        "idempotency_keys",
        sa.Column("id", sa.Uuid(), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("pharmacy_id", sa.Uuid(), nullable=False),
        # Keys belong to the user who sent them: two users can use the same key
        sa.Column("user_id", sa.Uuid(), nullable=False),
        # The Idempotency-Key header, exactly as sent (the API allows 1 to 100
        # printable characters; usually a UUID)
        sa.Column("key", sa.String(length=100), nullable=False),
        # The method and route template, e.g. "POST /api/v1/sales/{sale_id}/returns"
        sa.Column("endpoint", sa.String(length=200), nullable=False),
        # SHA-256, in hex, of the request body and path parameters as canonical
        # JSON: tells a true retry from a different request reusing the key
        sa.Column("request_hash", sa.String(length=64), nullable=False),
        # NULL only inside the request's own transaction, before it is filled in
        sa.Column("response_status", sa.Integer(), nullable=True),
        # JSON, not JSONB: JSON keeps the exact text it was given (key order and
        # spacing included), so a replay sends back the very bytes the first
        # response sent. JSONB would reorder the keys.
        sa.Column("response_body", postgresql.JSON(astext_type=sa.Text()), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_idempotency_keys")),
        sa.CheckConstraint("length(key) >= 1", name=op.f("ck_idempotency_keys_key_not_empty")),
        sa.CheckConstraint("request_hash ~ '^[0-9a-f]{64}$'", name=op.f("ck_idempotency_keys_request_hash_is_sha256")),
        # Both filled in together, and only ever with a success: a failed
        # request rolls back, so its key row is never saved
        sa.CheckConstraint(
            "(response_status IS NULL) = (response_body IS NULL)",
            name=op.f("ck_idempotency_keys_response_complete"),
        ),
        sa.CheckConstraint(
            "response_status BETWEEN 200 AND 299", name=op.f("ck_idempotency_keys_response_status_success")
        ),
        # GUARANTEES: the user belongs to the row's pharmacy (and so the
        # pharmacy exists, so no separate key to pharmacies is needed)
        sa.ForeignKeyConstraint(
            ["user_id", "pharmacy_id"],
            ["users.id", "users.pharmacy_id"],
            name=op.f("fk_idempotency_keys_user_id_users"),
        ),
        # One row per key per user. A second request with the same key, while
        # the first is still running, waits on this index until the first
        # commits, then finds its row (see app/core/idempotency.py). Its
        # index also finds a user's key, so no other index is needed.
        sa.UniqueConstraint("user_id", "key", name="uq_idempotency_keys_user_id_key"),
    )

    # --- sale_returns ---------------------------------------------------------------------
    op.create_table(
        "sale_returns",
        sa.Column("id", sa.Uuid(), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("pharmacy_id", sa.Uuid(), nullable=False),
        sa.Column("sale_id", sa.Uuid(), nullable=False),
        sa.Column("processed_by", sa.Uuid(), nullable=False),
        # Always the database's clock: the API never accepts it from the client
        sa.Column("returned_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("reason", sa.String(length=500), nullable=False),
        # BIGINT: see the sales migration's docstring
        sa.Column("refund_total_kobo", sa.BigInteger(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_sale_returns")),
        sa.CheckConstraint("length(trim(reason)) > 0", name=op.f("ck_sale_returns_reason_not_blank")),
        sa.CheckConstraint("refund_total_kobo >= 0", name=op.f("ck_sale_returns_refund_total_not_negative")),
        # GUARANTEES: the sale belongs to the return's pharmacy
        sa.ForeignKeyConstraint(
            ["sale_id", "pharmacy_id"],
            ["sales.id", "sales.pharmacy_id"],
            name=op.f("fk_sale_returns_sale_id_sales"),
        ),
        # GUARANTEES: the user who processed it belongs to the return's
        # pharmacy (and so the pharmacy exists)
        sa.ForeignKeyConstraint(
            ["processed_by", "pharmacy_id"],
            ["users.id", "users.pharmacy_id"],
            name=op.f("fk_sale_returns_processed_by_users"),
        ),
        # Lets return_lines reference (return_id, pharmacy_id)
        sa.UniqueConstraint("id", "pharmacy_id", name="uq_sale_returns_id_pharmacy_id"),
        # Lets return_lines reference (return_id, sale_id): see return_lines below
        sa.UniqueConstraint("id", "sale_id", name="uq_sale_returns_id_sale_id"),
    )
    # A pharmacy's returns by date (the list's default order and date filter)
    op.create_index("ix_sale_returns_pharmacy_id_returned_at", "sale_returns", ["pharmacy_id", "returned_at"])

    # --- return_lines -----------------------------------------------------------------------
    # Lets return_lines reference (sale_line_id, sale_id): see below. (id is
    # already unique on its own, so this never refuses an existing row.)
    op.create_unique_constraint("uq_sale_lines_id_sale_id", "sale_lines", ["id", "sale_id"])
    op.create_table(
        "return_lines",
        sa.Column("id", sa.Uuid(), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("pharmacy_id", sa.Uuid(), nullable=False),
        sa.Column("return_id", sa.Uuid(), nullable=False),
        # The sale being returned: always both the return's sale and the sale
        # line's sale (the two keys below make sure)
        sa.Column("sale_id", sa.Uuid(), nullable=False),
        # The line's position in its return, from 1 (keeps the lines in the order sent)
        sa.Column("line_number", sa.Integer(), nullable=False),
        sa.Column("sale_line_id", sa.Uuid(), nullable=False),
        # Always the sale line's product (the key below makes sure)
        sa.Column("product_id", sa.Uuid(), nullable=False),
        sa.Column("quantity", sa.Integer(), nullable=False),
        # quantity x the sale line's unit_price_kobo. BIGINT: see the sales migration
        sa.Column("refund_kobo", sa.BigInteger(), nullable=False),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_return_lines")),
        sa.CheckConstraint("line_number >= 1", name=op.f("ck_return_lines_line_number_positive")),
        sa.CheckConstraint("quantity > 0", name=op.f("ck_return_lines_quantity_positive")),
        sa.CheckConstraint("refund_kobo >= 0", name=op.f("ck_return_lines_refund_not_negative")),
        # GUARANTEES: the line's return belongs to the line's pharmacy
        sa.ForeignKeyConstraint(
            ["return_id", "pharmacy_id"],
            ["sale_returns.id", "sale_returns.pharmacy_id"],
            name=op.f("fk_return_lines_return_id_sale_returns"),
        ),
        # GUARANTEES: the sale line is in the line's pharmacy AND sold this
        # line's product, in one key: a return line can only bring back the
        # product its sale line sold
        sa.ForeignKeyConstraint(
            ["sale_line_id", "product_id", "pharmacy_id"],
            ["sale_lines.id", "sale_lines.product_id", "sale_lines.pharmacy_id"],
            name=op.f("fk_return_lines_sale_line_id_sale_lines"),
        ),
        # GUARANTEES, with the next key: the sale line belongs to the sale
        # being returned. This key ties the line's sale_id to its return's
        # sale, and the next ties it to its sale line's sale, so a return
        # line can't bring back a line of a different sale. (Named in full:
        # the naming convention would give these the same names as the keys above.)
        sa.ForeignKeyConstraint(
            ["return_id", "sale_id"],
            ["sale_returns.id", "sale_returns.sale_id"],
            name=op.f("fk_return_lines_return_id_sale_id_sale_returns"),
        ),
        sa.ForeignKeyConstraint(
            ["sale_line_id", "sale_id"],
            ["sale_lines.id", "sale_lines.sale_id"],
            name=op.f("fk_return_lines_sale_line_id_sale_id_sale_lines"),
        ),
        # Each line number once per return. Its index also finds a return's
        # lines, so return_id needs no index of its own.
        sa.UniqueConstraint("return_id", "line_number", name="uq_return_lines_return_id_line_number"),
        sa.UniqueConstraint("id", "pharmacy_id", name="uq_return_lines_id_pharmacy_id"),
        # Lets stock_movements reference (return_line_id, product_id, pharmacy_id)
        sa.UniqueConstraint("id", "product_id", "pharmacy_id", name="uq_return_lines_id_product_id_pharmacy_id"),
    )
    # How much of a sale line has already come back: read on every return and
    # every time a sale is shown (quantity_returned)
    op.create_index("ix_return_lines_sale_line_id", "return_lines", ["sale_line_id"])

    # --- stock_movements: link returned stock to its return line ------------------------------
    # As with sale_line_id in the sales migration, none of this updates or
    # deletes a row, so the append only trigger doesn't fire: ADD COLUMN with
    # no default only changes the table's definition, and ADD CONSTRAINT only
    # reads the rows to check them.
    op.add_column("stock_movements", sa.Column("return_line_id", sa.Uuid(), nullable=True))
    # GUARANTEES: the return line is for this movement's product AND
    # pharmacy. Returned stock of product A can't be put back for a line
    # returning product B, or for another pharmacy's return.
    op.create_foreign_key(
        op.f("fk_stock_movements_return_line_id_return_lines"),
        "stock_movements",
        "return_lines",
        ["return_line_id", "product_id", "pharmacy_id"],
        ["id", "product_id", "pharmacy_id"],
    )
    # A returned movement must name its return line, and only a returned
    # movement may. Fails if a returned movement already exists: until now
    # nothing in the API could record one, so a database used through the API
    # has none.
    op.create_check_constraint(
        op.f("ck_stock_movements_return_line_only_for_returned"),
        "stock_movements",
        "(movement_type = 'returned') = (return_line_id IS NOT NULL)",
    )
    # Which batches a return line put stock back into
    op.create_index("ix_stock_movements_return_line_id", "stock_movements", ["return_line_id"])

    # --- returns are immutable -------------------------------------------------------------------
    # The refuse_change() function from the stock migration: any UPDATE or
    # DELETE raises an error. Row triggers, so TRUNCATE (the tests' cleanup)
    # still works.
    op.execute(
        """
        CREATE TRIGGER sale_returns_immutable
        BEFORE UPDATE OR DELETE ON sale_returns
        FOR EACH ROW EXECUTE FUNCTION refuse_change()
        """
    )
    op.execute(
        """
        CREATE TRIGGER return_lines_immutable
        BEFORE UPDATE OR DELETE ON return_lines
        FOR EACH ROW EXECUTE FUNCTION refuse_change()
        """
    )


def refusal(table: str) -> str:
    # Doubled quotes: this goes inside an SQL string
    return (
        f"Can''t undo this migration: the {table} table has rows, and they are permanent records. "
        f"It can only be undone on a database where {table} is empty."
    )


def refuse_if_rows(*tables: str) -> None:
    """Stop the downgrade, with a clear error, if any of these tables has a
    row. Checked in the order given: list a table before the one it points at,
    so the error names the most specific table."""
    checks = "".join(
        f"""
            IF EXISTS (SELECT 1 FROM {table}) THEN
                RAISE EXCEPTION '{refusal(table)}';
            END IF;"""
        for table in tables
    )
    op.execute(f"DO $$\nBEGIN{checks}\nEND\n$$")


def downgrade() -> None:
    # Refuses once any return has been recorded. Nothing else would stop it:
    # dropping tables doesn't fire the row triggers, so the returns, and the
    # link from each returned movement to its return line, would silently be
    # lost. Undoing this migration is for a database without returns.
    # (idempotency_keys only holds replies to replay, not history.)
    refuse_if_rows("return_lines", "sale_returns")
    op.execute("DROP TRIGGER return_lines_immutable ON return_lines")
    op.execute("DROP TRIGGER sale_returns_immutable ON sale_returns")
    op.drop_index("ix_stock_movements_return_line_id", table_name="stock_movements")
    op.drop_constraint(op.f("ck_stock_movements_return_line_only_for_returned"), "stock_movements", type_="check")
    op.drop_constraint(op.f("fk_stock_movements_return_line_id_return_lines"), "stock_movements", type_="foreignkey")
    op.drop_column("stock_movements", "return_line_id")
    op.drop_index("ix_return_lines_sale_line_id", table_name="return_lines")
    op.drop_table("return_lines")
    op.drop_constraint("uq_sale_lines_id_sale_id", "sale_lines", type_="unique")
    op.drop_index("ix_sale_returns_pharmacy_id_returned_at", table_name="sale_returns")
    op.drop_table("sale_returns")
    op.drop_table("idempotency_keys")
