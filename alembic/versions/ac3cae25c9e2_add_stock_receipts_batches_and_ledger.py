"""add stock receipts, batches and the stock ledger

Revision ID: ac3cae25c9e2
Revises: dbde0d3478af
Create Date: 2026-12-16

Slice E (Milestone 2): receiving stock.

- stock_receipts: one delivery (who from, when, who received it).
- batches: one batch of one product from one receipt, with its batch number,
  expiry date and unit cost.
- stock_movements: the ledger. Every change in stock is a row here, and stock
  on hand is always SUM(quantity). Rows can only be added, never changed or
  deleted; batches can't be changed or deleted either. A mistake is corrected
  by adding a new movement, so the full history is always kept.

How the composite foreign keys work: each new table has a pharmacy_id, and
every reference to another pharmacy-owned row is a foreign key on the pair
(that row's id, pharmacy_id) instead of the id alone. The referenced row must
then have the SAME pharmacy_id as the row pointing at it, so the database
itself refuses a reference across pharmacies, even if the API had a bug. The
(id, pharmacy_id) unique constraints made in Slice D (products, suppliers),
and here (users, stock_receipts, batches), exist so these keys are allowed:
a foreign key can only reference columns covered by a unique constraint.

A NULL in a composite foreign key (an optional supplier or receipt) means
the key isn't checked at all for that row (PostgreSQL's default MATCH SIMPLE).
That is what we want: no supplier means nothing to check.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "ac3cae25c9e2"
down_revision: str | Sequence[str] | None = "dbde0d3478af"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # --- users: same pharmacy key -------------------------------------------------
    # Lets receipts and movements reference (user_id, pharmacy_id): the user who
    # received or recorded stock must belong to the same pharmacy
    op.create_unique_constraint("uq_users_id_pharmacy_id", "users", ["id", "pharmacy_id"])

    # --- stock_receipts -------------------------------------------------------------
    op.create_table(
        "stock_receipts",
        sa.Column("id", sa.Uuid(), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("pharmacy_id", sa.Uuid(), nullable=False),
        sa.Column("supplier_id", sa.Uuid(), nullable=True),
        # The supplier's invoice or delivery note number
        sa.Column("reference", sa.String(length=100), nullable=True),
        sa.Column("received_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("received_by", sa.Uuid(), nullable=False),
        sa.Column("notes", sa.String(length=1000), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_stock_receipts")),
        sa.CheckConstraint("length(trim(reference)) > 0", name=op.f("ck_stock_receipts_reference_not_blank")),
        sa.CheckConstraint("length(trim(notes)) > 0", name=op.f("ck_stock_receipts_notes_not_blank")),
        # GUARANTEES: the supplier (when there is one) belongs to this receipt's
        # pharmacy. A receipt can't name another pharmacy's supplier.
        sa.ForeignKeyConstraint(
            ["supplier_id", "pharmacy_id"],
            ["suppliers.id", "suppliers.pharmacy_id"],
            name=op.f("fk_stock_receipts_supplier_id_suppliers"),
        ),
        # GUARANTEES: the user who received the stock belongs to this receipt's
        # pharmacy. As received_by is required, this also proves the pharmacy
        # exists, so no separate foreign key to pharmacies is needed.
        sa.ForeignKeyConstraint(
            ["received_by", "pharmacy_id"],
            ["users.id", "users.pharmacy_id"],
            name=op.f("fk_stock_receipts_received_by_users"),
        ),
        # Lets batches and movements reference (receipt_id, pharmacy_id)
        sa.UniqueConstraint("id", "pharmacy_id", name="uq_stock_receipts_id_pharmacy_id"),
    )
    # A pharmacy's receipts by date (the list's default order and date filter)
    op.create_index("ix_stock_receipts_pharmacy_id_received_at", "stock_receipts", ["pharmacy_id", "received_at"])

    # --- batches --------------------------------------------------------------------
    op.create_table(
        "batches",
        sa.Column("id", sa.Uuid(), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("pharmacy_id", sa.Uuid(), nullable=False),
        sa.Column("product_id", sa.Uuid(), nullable=False),
        sa.Column("receipt_id", sa.Uuid(), nullable=False),
        # The batch's position in its receipt, from 1. A receipt's batches are
        # saved in one transaction, so they share created_at, and their ids are
        # random: this is what keeps the lines in the order they were sent.
        sa.Column("line_number", sa.Integer(), nullable=False),
        sa.Column("batch_number", sa.String(length=50), nullable=False),
        # NULL for products that don't expire
        sa.Column("expiry_date", sa.Date(), nullable=True),
        sa.Column("unit_cost_kobo", sa.Integer(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_batches")),
        sa.CheckConstraint("length(trim(batch_number)) > 0", name=op.f("ck_batches_batch_number_not_blank")),
        sa.CheckConstraint("unit_cost_kobo >= 0", name=op.f("ck_batches_unit_cost_not_negative")),
        sa.CheckConstraint("line_number >= 1", name=op.f("ck_batches_line_number_positive")),
        # GUARANTEES: the batch's product belongs to the batch's pharmacy
        sa.ForeignKeyConstraint(
            ["product_id", "pharmacy_id"],
            ["products.id", "products.pharmacy_id"],
            name=op.f("fk_batches_product_id_products"),
        ),
        # GUARANTEES: the receipt the batch came in on belongs to the batch's
        # pharmacy (so the product and receipt are in the same pharmacy too)
        sa.ForeignKeyConstraint(
            ["receipt_id", "pharmacy_id"],
            ["stock_receipts.id", "stock_receipts.pharmacy_id"],
            name=op.f("fk_batches_receipt_id_stock_receipts"),
        ),
        # Lets later tables (sale lines) reference (batch_id, pharmacy_id)
        sa.UniqueConstraint("id", "pharmacy_id", name="uq_batches_id_pharmacy_id"),
        # Lets stock_movements reference (batch_id, product_id, pharmacy_id):
        # see the batch key on stock_movements below
        sa.UniqueConstraint("id", "product_id", "pharmacy_id", name="uq_batches_id_product_id_pharmacy_id"),
        # Each line number once per receipt. Its index also finds a receipt's
        # batches, so receipt_id needs no index of its own.
        sa.UniqueConstraint("receipt_id", "line_number", name="uq_batches_receipt_id_line_number"),
    )
    # A product's batches soonest expiry first, for first expired first out
    op.create_index(
        "ix_batches_pharmacy_id_product_id_expiry_date", "batches", ["pharmacy_id", "product_id", "expiry_date"]
    )

    # --- stock_movements (the ledger) -------------------------------------------------
    op.create_table(
        "stock_movements",
        sa.Column("id", sa.Uuid(), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("pharmacy_id", sa.Uuid(), nullable=False),
        sa.Column("product_id", sa.Uuid(), nullable=False),
        sa.Column("batch_id", sa.Uuid(), nullable=False),
        sa.Column("movement_type", sa.String(length=20), nullable=False),
        # Positive adds stock, negative takes it away
        sa.Column("quantity", sa.Integer(), nullable=False),
        sa.Column("receipt_id", sa.Uuid(), nullable=True),
        sa.Column("reason", sa.String(length=500), nullable=True),
        sa.Column("created_by", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_stock_movements")),
        # Must match app.models.stock.MovementType
        sa.CheckConstraint(
            "movement_type IN ('received', 'sold', 'returned', 'adjusted', 'written_off')",
            name=op.f("ck_stock_movements_movement_type_valid"),
        ),
        # A movement of nothing is not a movement
        sa.CheckConstraint("quantity <> 0", name=op.f("ck_stock_movements_quantity_not_zero")),
        # The sign must match the type: stock in is positive, stock out is
        # negative, and only an adjustment (a count correction) can be either
        sa.CheckConstraint(
            "(movement_type IN ('received', 'returned') AND quantity > 0)"
            " OR (movement_type IN ('sold', 'written_off') AND quantity < 0)"
            " OR (movement_type = 'adjusted' AND quantity <> 0)",
            name=op.f("ck_stock_movements_quantity_sign_matches_type"),
        ),
        sa.CheckConstraint("length(trim(reason)) > 0", name=op.f("ck_stock_movements_reason_not_blank")),
        # GUARANTEES: the batch belongs to this movement's product AND to its
        # pharmacy, in one key. A movement can't record product A's stock
        # against product B's batch, or against another pharmacy's batch. As
        # the batch itself is tied to its product and pharmacy, this also
        # proves the product is in this pharmacy, so no separate product key
        # is needed.
        sa.ForeignKeyConstraint(
            ["batch_id", "product_id", "pharmacy_id"],
            ["batches.id", "batches.product_id", "batches.pharmacy_id"],
            name=op.f("fk_stock_movements_batch_id_batches"),
        ),
        # GUARANTEES: the receipt (when there is one) belongs to this
        # movement's pharmacy
        sa.ForeignKeyConstraint(
            ["receipt_id", "pharmacy_id"],
            ["stock_receipts.id", "stock_receipts.pharmacy_id"],
            name=op.f("fk_stock_movements_receipt_id_stock_receipts"),
        ),
        # GUARANTEES: the user who recorded the movement belongs to this
        # movement's pharmacy
        sa.ForeignKeyConstraint(
            ["created_by", "pharmacy_id"],
            ["users.id", "users.pharmacy_id"],
            name=op.f("fk_stock_movements_created_by_users"),
        ),
    )
    # Stock on hand for a product (SUM over its movements), and per batch
    op.create_index("ix_stock_movements_pharmacy_id_product_id", "stock_movements", ["pharmacy_id", "product_id"])
    op.create_index("ix_stock_movements_batch_id", "stock_movements", ["batch_id"])

    # --- append only ----------------------------------------------------------------
    # One function for both tables: it refuses the change by raising an error,
    # which rolls back the whole statement. TG_TABLE_NAME and TG_OP name the
    # table and the operation (UPDATE or DELETE) in the message.
    op.execute(
        """
        CREATE FUNCTION refuse_change() RETURNS trigger AS $$
        BEGIN
            RAISE EXCEPTION '% rows can''t be changed or deleted (% refused); record a new movement instead',
                TG_TABLE_NAME, TG_OP
                USING ERRCODE = 'restrict_violation';
        END;
        $$ LANGUAGE plpgsql
        """
    )
    # BEFORE ... FOR EACH ROW: runs for every row an UPDATE or DELETE touches,
    # before it happens. These are row triggers, and TRUNCATE doesn't fire row
    # triggers, so TRUNCATE still empties the tables. The tests rely on that to
    # clean up between tests. The app never runs TRUNCATE, and on a real
    # database only the table's owner can, as a deliberate admin action.
    op.execute(
        """
        CREATE TRIGGER stock_movements_append_only
        BEFORE UPDATE OR DELETE ON stock_movements
        FOR EACH ROW EXECUTE FUNCTION refuse_change()
        """
    )
    op.execute(
        """
        CREATE TRIGGER batches_immutable
        BEFORE UPDATE OR DELETE ON batches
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
    # Refuses if the ledger, a batch or a receipt has ever been recorded:
    # DROP TABLE doesn't fire the row triggers, so without this the whole
    # stock history would silently be lost. Undoing this migration is for a
    # database that has never received stock.
    refuse_if_rows("stock_movements", "batches", "stock_receipts")
    op.execute("DROP TRIGGER batches_immutable ON batches")
    op.execute("DROP TRIGGER stock_movements_append_only ON stock_movements")
    op.execute("DROP FUNCTION refuse_change()")
    op.drop_index("ix_stock_movements_batch_id", table_name="stock_movements")
    op.drop_index("ix_stock_movements_pharmacy_id_product_id", table_name="stock_movements")
    op.drop_table("stock_movements")
    op.drop_index("ix_batches_pharmacy_id_product_id_expiry_date", table_name="batches")
    op.drop_table("batches")
    op.drop_index("ix_stock_receipts_pharmacy_id_received_at", table_name="stock_receipts")
    op.drop_table("stock_receipts")
    op.drop_constraint("uq_users_id_pharmacy_id", "users", type_="unique")
