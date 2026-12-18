"""add customers, sales and sale lines

Revision ID: 5c8e2a91f0d3
Revises: e4b7c19d52a6
Create Date: 2026-12-17

Slice G (Milestone 3): customers, sales and the lines of each sale, and a
link from every "sold" movement in the ledger to the sale line it was for.

- customers: who a pharmacy sells to. Contact details only: Stocktrail must
  not store medical or prescription information, so there is no notes field.
- sales: one sale at the counter. Never changed or deleted.
- sale_lines: one product on a sale, at the price it sold for (copied from
  the product, so a later price change doesn't rewrite history). Never
  changed or deleted.
- stock_movements.sale_line_id: which sale line a sold movement was for. A
  line sold from two batches has two sold movements, one per batch.

Money: every total is a BIGINT. A normal PostgreSQL integer tops out at
2,147,483,647, which in kobo is only about 21.4 million naira, and one large
sale could pass that. A BIGINT goes up to about 92 quadrillion naira.
(unit_price_kobo stays an integer, the same type as the product's
selling_price_kobo it is copied from.)

Composite foreign keys keep every reference inside one pharmacy, as in the
stock migration: see that migration's docstring for how they work.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "5c8e2a91f0d3"
down_revision: str | Sequence[str] | None = "e4b7c19d52a6"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # --- customers --------------------------------------------------------------------
    op.create_table(
        "customers",
        sa.Column("id", sa.Uuid(), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("pharmacy_id", sa.Uuid(), nullable=False),
        sa.Column("full_name", sa.String(length=200), nullable=False),
        # Checked by the API (digits, spaces, +, - and brackets), as for suppliers
        sa.Column("phone", sa.String(length=30), nullable=True),
        sa.Column("email", sa.String(length=254), nullable=True),
        sa.Column("is_active", sa.Boolean(), server_default=sa.true(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_customers")),
        # RESTRICT: a pharmacy can't be deleted while it has customers
        sa.ForeignKeyConstraint(
            ["pharmacy_id"],
            ["pharmacies.id"],
            name=op.f("fk_customers_pharmacy_id_pharmacies"),
            ondelete="RESTRICT",
        ),
        sa.CheckConstraint("length(trim(full_name)) > 0", name=op.f("ck_customers_full_name_not_blank")),
        # Emails are compared exactly, so they are stored lowercase
        sa.CheckConstraint("email = lower(email)", name=op.f("ck_customers_email_lowercase")),
        # Lets sales reference (customer_id, pharmacy_id)
        sa.UniqueConstraint("id", "pharmacy_id", name="uq_customers_id_pharmacy_id"),
    )
    # Searching and sorting by name, ignoring case. NOT unique: two customers
    # can have the same name. It starts with pharmacy_id, so it also makes the
    # foreign key to pharmacies fast to check.
    op.create_index(
        "ix_customers_pharmacy_id_lower_full_name", "customers", ["pharmacy_id", sa.text("lower(full_name)")]
    )
    # updated_at is set on every UPDATE by the set_updated_at() function the
    # products migration created; this only attaches it to customers
    op.execute(
        """
        CREATE TRIGGER customers_set_updated_at
        BEFORE UPDATE ON customers
        FOR EACH ROW EXECUTE FUNCTION set_updated_at()
        """
    )

    # --- sales --------------------------------------------------------------------------
    op.create_table(
        "sales",
        sa.Column("id", sa.Uuid(), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("pharmacy_id", sa.Uuid(), nullable=False),
        # NULL for a walk-in customer nobody recorded
        sa.Column("customer_id", sa.Uuid(), nullable=True),
        sa.Column("sold_by", sa.Uuid(), nullable=False),
        # Always the database's clock: the API never accepts it from the client
        sa.Column("sold_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("payment_method", sa.String(length=20), nullable=False),
        # BIGINT: see the docstring
        sa.Column("total_kobo", sa.BigInteger(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_sales")),
        # Must match app.models.sale.PaymentMethod
        sa.CheckConstraint("payment_method IN ('cash', 'transfer', 'pos')", name=op.f("ck_sales_payment_method_valid")),
        sa.CheckConstraint("total_kobo >= 0", name=op.f("ck_sales_total_not_negative")),
        # GUARANTEES: the customer (when there is one) belongs to the sale's
        # pharmacy. NULL customer: the key isn't checked.
        sa.ForeignKeyConstraint(
            ["customer_id", "pharmacy_id"],
            ["customers.id", "customers.pharmacy_id"],
            name=op.f("fk_sales_customer_id_customers"),
        ),
        # GUARANTEES: the seller belongs to the sale's pharmacy. As sold_by is
        # required, this also proves the pharmacy exists, so no separate
        # foreign key to pharmacies is needed.
        sa.ForeignKeyConstraint(
            ["sold_by", "pharmacy_id"],
            ["users.id", "users.pharmacy_id"],
            name=op.f("fk_sales_sold_by_users"),
        ),
        # Lets sale_lines reference (sale_id, pharmacy_id)
        sa.UniqueConstraint("id", "pharmacy_id", name="uq_sales_id_pharmacy_id"),
    )
    # A pharmacy's sales by date (the list's default order and date filter)
    op.create_index("ix_sales_pharmacy_id_sold_at", "sales", ["pharmacy_id", "sold_at"])

    # --- sale_lines -----------------------------------------------------------------------
    op.create_table(
        "sale_lines",
        sa.Column("id", sa.Uuid(), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("pharmacy_id", sa.Uuid(), nullable=False),
        sa.Column("sale_id", sa.Uuid(), nullable=False),
        # The line's position in its sale, from 1 (keeps the lines in the order sent)
        sa.Column("line_number", sa.Integer(), nullable=False),
        sa.Column("product_id", sa.Uuid(), nullable=False),
        sa.Column("quantity", sa.Integer(), nullable=False),
        # Copied from products.selling_price_kobo at the moment of sale
        sa.Column("unit_price_kobo", sa.Integer(), nullable=False),
        # BIGINT: see the docstring
        sa.Column("line_total_kobo", sa.BigInteger(), nullable=False),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_sale_lines")),
        sa.CheckConstraint("line_number >= 1", name=op.f("ck_sale_lines_line_number_positive")),
        sa.CheckConstraint("quantity > 0", name=op.f("ck_sale_lines_quantity_positive")),
        sa.CheckConstraint("unit_price_kobo >= 0", name=op.f("ck_sale_lines_unit_price_not_negative")),
        # The total can't disagree with the quantity and price. quantity is
        # cast to BIGINT first: PostgreSQL works out integer x integer as an
        # integer, which would overflow (an error) for exactly the large
        # totals the BIGINT column is there for.
        sa.CheckConstraint(
            "line_total_kobo = CAST(quantity AS BIGINT) * unit_price_kobo",
            name=op.f("ck_sale_lines_line_total_matches"),
        ),
        # GUARANTEES: the line's sale belongs to the line's pharmacy
        sa.ForeignKeyConstraint(
            ["sale_id", "pharmacy_id"],
            ["sales.id", "sales.pharmacy_id"],
            name=op.f("fk_sale_lines_sale_id_sales"),
        ),
        # GUARANTEES: the product sold belongs to the line's pharmacy (and so
        # to the sale's pharmacy)
        sa.ForeignKeyConstraint(
            ["product_id", "pharmacy_id"],
            ["products.id", "products.pharmacy_id"],
            name=op.f("fk_sale_lines_product_id_products"),
        ),
        # Each line number once per sale. Its index also finds a sale's lines,
        # so sale_id needs no index of its own.
        sa.UniqueConstraint("sale_id", "line_number", name="uq_sale_lines_sale_id_line_number"),
        # Lets later tables (returns) reference (sale_line_id, pharmacy_id)
        sa.UniqueConstraint("id", "pharmacy_id", name="uq_sale_lines_id_pharmacy_id"),
        # Lets stock_movements reference (sale_line_id, product_id, pharmacy_id):
        # see the sale line key on stock_movements below
        sa.UniqueConstraint("id", "product_id", "pharmacy_id", name="uq_sale_lines_id_product_id_pharmacy_id"),
    )

    # --- stock_movements: link sold stock to its sale line -----------------------------------
    # Why this doesn't trip the append only trigger: the trigger is a row
    # trigger on UPDATE and DELETE, and nothing here updates or deletes a row.
    # ADD COLUMN with no default only changes the table's definition: existing
    # rows aren't rewritten, they simply read the new column as NULL. ADD
    # CONSTRAINT then reads every row to check it, which writes nothing.
    # (Even when PostgreSQL does rewrite a table, for some ALTERs, that is not
    # an UPDATE, so row triggers don't fire for it.)
    op.add_column("stock_movements", sa.Column("sale_line_id", sa.Uuid(), nullable=True))
    # GUARANTEES: the sale line belongs to this movement's product AND
    # pharmacy, in one key. A sold movement can't take product A's stock for a
    # line selling product B, or for another pharmacy's sale.
    op.create_foreign_key(
        op.f("fk_stock_movements_sale_line_id_sale_lines"),
        "stock_movements",
        "sale_lines",
        ["sale_line_id", "product_id", "pharmacy_id"],
        ["id", "product_id", "pharmacy_id"],
    )
    # A sold movement must name its sale line, and only a sold movement may.
    # (Both sides are true or both false.) Existing rows pass: until now
    # nothing could record a sale, so there are no sold movements, and
    # every sale_line_id is NULL.
    op.create_check_constraint(
        op.f("ck_stock_movements_sale_line_only_for_sold"),
        "stock_movements",
        "(movement_type = 'sold') = (sale_line_id IS NOT NULL)",
    )
    # Which batches a sale line was taken from (reading a sale back)
    op.create_index("ix_stock_movements_sale_line_id", "stock_movements", ["sale_line_id"])

    # --- sales are immutable ------------------------------------------------------------------
    # The refuse_change() function from the stock migration, attached to both
    # tables: any UPDATE or DELETE of a row raises an error. A mistake is put
    # right by a new record (a return, in a later slice), never by editing.
    # Row triggers, so TRUNCATE (the tests' cleanup) still works.
    op.execute(
        """
        CREATE TRIGGER sales_immutable
        BEFORE UPDATE OR DELETE ON sales
        FOR EACH ROW EXECUTE FUNCTION refuse_change()
        """
    )
    op.execute(
        """
        CREATE TRIGGER sale_lines_immutable
        BEFORE UPDATE OR DELETE ON sale_lines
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
    # Refuses once any sale has been recorded. Nothing else would stop it:
    # dropping tables and columns doesn't fire the row triggers, so the
    # sales, their lines, and the link from each sold movement to its sale
    # line would silently be lost. Undoing this migration is for a database
    # without sales. (With sale_lines empty, no movement can point at one,
    # so dropping sale_line_id loses nothing either.)
    refuse_if_rows("sale_lines", "sales")
    op.execute("DROP TRIGGER sale_lines_immutable ON sale_lines")
    op.execute("DROP TRIGGER sales_immutable ON sales")
    op.drop_index("ix_stock_movements_sale_line_id", table_name="stock_movements")
    op.drop_constraint(op.f("ck_stock_movements_sale_line_only_for_sold"), "stock_movements", type_="check")
    op.drop_constraint(op.f("fk_stock_movements_sale_line_id_sale_lines"), "stock_movements", type_="foreignkey")
    op.drop_column("stock_movements", "sale_line_id")
    op.drop_table("sale_lines")
    op.drop_index("ix_sales_pharmacy_id_sold_at", table_name="sales")
    op.drop_table("sales")
    # set_updated_at() belongs to the products migration, so it stays
    op.execute("DROP TRIGGER customers_set_updated_at ON customers")
    op.drop_index("ix_customers_pharmacy_id_lower_full_name", table_name="customers")
    op.drop_table("customers")
