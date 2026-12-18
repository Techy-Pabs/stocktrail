"""Sales: what was sold, to whom, by whom and for how much. Never changed or
deleted (see the migration's triggers).

Every money total is a BIGINT. A normal PostgreSQL integer tops out at
2,147,483,647, which in kobo is only about 21.4 million naira: one large
sale could pass that. A BIGINT goes past 92 quadrillion naira.
"""

import uuid
from datetime import datetime
from enum import StrEnum

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    DateTime,
    ForeignKeyConstraint,
    Index,
    Integer,
    String,
    UniqueConstraint,
    Uuid,
    func,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base


class PaymentMethod(StrEnum):
    CASH = "cash"
    TRANSFER = "transfer"  # a bank transfer
    POS = "pos"  # a card, on a POS terminal


# Must list the same methods as PaymentMethod; tests/test_sales_db.py checks they agree
PAYMENT_METHOD_CHECK_SQL = "payment_method IN ('cash', 'transfer', 'pos')"


def _uuid_pk() -> Mapped[uuid.UUID]:
    return mapped_column(Uuid, primary_key=True, default=uuid.uuid4, server_default=text("gen_random_uuid()"))


class Sale(Base):
    """One sale at the counter."""

    __tablename__ = "sales"
    __table_args__ = (
        CheckConstraint(PAYMENT_METHOD_CHECK_SQL, name="payment_method_valid"),
        CheckConstraint("total_kobo >= 0", name="total_not_negative"),
        # The customer, if any, is in the sale's pharmacy (NULL customer: not checked)
        ForeignKeyConstraint(["customer_id", "pharmacy_id"], ["customers.id", "customers.pharmacy_id"]),
        # The seller is in the sale's pharmacy (and so the pharmacy exists)
        ForeignKeyConstraint(["sold_by", "pharmacy_id"], ["users.id", "users.pharmacy_id"]),
        # For sale_lines to reference (sale_id, pharmacy_id)
        UniqueConstraint("id", "pharmacy_id", name="uq_sales_id_pharmacy_id"),
        # Listing a pharmacy's sales newest first, and by date range
        Index("ix_sales_pharmacy_id_sold_at", "pharmacy_id", "sold_at"),
    )

    id: Mapped[uuid.UUID] = _uuid_pk()
    pharmacy_id: Mapped[uuid.UUID] = mapped_column(Uuid)
    customer_id: Mapped[uuid.UUID | None] = mapped_column(Uuid)
    sold_by: Mapped[uuid.UUID] = mapped_column(Uuid)
    # Always the database's clock: never sent by the client
    sold_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    payment_method: Mapped[str] = mapped_column(String(20))
    total_kobo: Mapped[int] = mapped_column(BigInteger)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class SaleLine(Base):
    """One product on a sale, at the price it was sold for."""

    __tablename__ = "sale_lines"
    __table_args__ = (
        CheckConstraint("line_number >= 1", name="line_number_positive"),
        CheckConstraint("quantity > 0", name="quantity_positive"),
        CheckConstraint("unit_price_kobo >= 0", name="unit_price_not_negative"),
        # quantity is cast to BIGINT first: integer x integer is worked out as
        # an integer, which would overflow before the comparison
        CheckConstraint("line_total_kobo = CAST(quantity AS BIGINT) * unit_price_kobo", name="line_total_matches"),
        # The sale is in the line's pharmacy
        ForeignKeyConstraint(["sale_id", "pharmacy_id"], ["sales.id", "sales.pharmacy_id"]),
        # The product is in the line's pharmacy
        ForeignKeyConstraint(["product_id", "pharmacy_id"], ["products.id", "products.pharmacy_id"]),
        # A sale's lines in order (also its index for finding a sale's lines)
        UniqueConstraint("sale_id", "line_number", name="uq_sale_lines_sale_id_line_number"),
        UniqueConstraint("id", "pharmacy_id", name="uq_sale_lines_id_pharmacy_id"),
        # For stock_movements to reference (sale_line_id, product_id, pharmacy_id)
        UniqueConstraint("id", "product_id", "pharmacy_id", name="uq_sale_lines_id_product_id_pharmacy_id"),
        # For return_lines to reference (sale_line_id, sale_id): a return line
        # can only bring back a line of the sale being returned
        UniqueConstraint("id", "sale_id", name="uq_sale_lines_id_sale_id"),
    )

    id: Mapped[uuid.UUID] = _uuid_pk()
    pharmacy_id: Mapped[uuid.UUID] = mapped_column(Uuid)
    sale_id: Mapped[uuid.UUID] = mapped_column(Uuid)
    line_number: Mapped[int] = mapped_column(Integer)
    product_id: Mapped[uuid.UUID] = mapped_column(Uuid)
    quantity: Mapped[int] = mapped_column(Integer)
    # Copied from the product when sold, so a later price change doesn't touch it
    unit_price_kobo: Mapped[int] = mapped_column(Integer)
    line_total_kobo: Mapped[int] = mapped_column(BigInteger)
