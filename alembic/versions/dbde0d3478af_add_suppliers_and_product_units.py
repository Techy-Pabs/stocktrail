"""add suppliers and product units

Revision ID: dbde0d3478af
Revises: 2f92bd8f480b
Create Date: 2026-12-01

Slice D (Milestone 2): each pharmacy's suppliers, the selling unit a
product's stock is counted in, and unique (id, pharmacy_id) keys on products
and suppliers.

Why (id, pharmacy_id) keys: id alone is already unique, so these add no new
rule for the rows themselves. They exist so that later tables (stock batches,
deliveries, sales) can point at a product or supplier with a composite foreign
key on (product_id, pharmacy_id) instead of product_id alone. A foreign key
can only reference columns covered by a unique constraint, and with the
composite key the database itself refuses a row whose product or supplier
belongs to a different pharmacy than the row. The API already never mixes
pharmacies; this makes a bug that tried to impossible to save.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "dbde0d3478af"
down_revision: str | Sequence[str] | None = "2f92bd8f480b"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # --- products: selling unit -------------------------------------------------
    # NOT NULL with a default of 'unit': existing products get 'unit', so the
    # column can be required straight away
    op.add_column(
        "products",
        sa.Column("unit", sa.String(length=30), server_default=sa.text("'unit'"), nullable=False),
    )
    op.create_check_constraint(op.f("ck_products_unit_not_blank"), "products", "length(trim(unit)) > 0")

    # --- products: same pharmacy key (see the docstring above) --------------------
    op.create_unique_constraint("uq_products_id_pharmacy_id", "products", ["id", "pharmacy_id"])

    # --- suppliers ----------------------------------------------------------------
    op.create_table(
        "suppliers",
        sa.Column("id", sa.Uuid(), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("pharmacy_id", sa.Uuid(), nullable=False),
        sa.Column("name", sa.String(length=200), nullable=False),
        sa.Column("phone", sa.String(length=30), nullable=True),
        sa.Column("email", sa.String(length=254), nullable=True),
        sa.Column("address", sa.String(length=500), nullable=True),
        sa.Column("is_active", sa.Boolean(), server_default=sa.true(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_suppliers")),
        # RESTRICT: a pharmacy can't be deleted while it has suppliers
        sa.ForeignKeyConstraint(
            ["pharmacy_id"],
            ["pharmacies.id"],
            name=op.f("fk_suppliers_pharmacy_id_pharmacies"),
            ondelete="RESTRICT",
        ),
        sa.CheckConstraint("length(trim(name)) > 0", name=op.f("ck_suppliers_name_not_blank")),
        # Emails are compared exactly, so they are stored lowercase
        sa.CheckConstraint("email = lower(email)", name=op.f("ck_suppliers_email_lowercase")),
        # Same pharmacy key, for deliveries later (see the docstring above)
        sa.UniqueConstraint("id", "pharmacy_id", name="uq_suppliers_id_pharmacy_id"),
    )

    # A name is unique within a pharmacy ignoring case ("Emzor" and "EMZOR"
    # clash), but two pharmacies can each have a supplier with the same name.
    # An index on the expression lower(name), not on name itself. It also
    # makes the pharmacy_id foreign key fast to check, as it starts with it.
    op.create_index(
        "uq_suppliers_pharmacy_id_lower_name",
        "suppliers",
        ["pharmacy_id", sa.text("lower(name)")],
        unique=True,
    )

    # updated_at is set on every UPDATE by the set_updated_at() function the
    # products migration created; this only attaches it to suppliers
    op.execute(
        """
        CREATE TRIGGER suppliers_set_updated_at
        BEFORE UPDATE ON suppliers
        FOR EACH ROW EXECUTE FUNCTION set_updated_at()
        """
    )


def downgrade() -> None:
    # The set_updated_at() function belongs to the products migration, so it stays
    op.execute("DROP TRIGGER suppliers_set_updated_at ON suppliers")
    op.drop_index("uq_suppliers_pharmacy_id_lower_name", table_name="suppliers")
    op.drop_table("suppliers")
    op.drop_constraint("uq_products_id_pharmacy_id", "products", type_="unique")
    op.drop_constraint(op.f("ck_products_unit_not_blank"), "products", type_="check")
    op.drop_column("products", "unit")
