"""Stock: receipts (deliveries), batches and the stock movement ledger.

Quantities are never stored on a product or batch. They are always the sum
of a batch's or product's rows in stock_movements, which can only ever be
added to (see the migration's triggers).

Every reference between these tables, and to products, suppliers and users,
is a composite foreign key that includes pharmacy_id, so the database itself
refuses a row that points at another pharmacy's data. See the migration for
what each key guarantees.
"""

import uuid
from datetime import date, datetime
from enum import StrEnum

from sqlalchemy import (
    CheckConstraint,
    Date,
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


class MovementType(StrEnum):
    RECEIVED = "received"  # stock in from a supplier: positive
    SOLD = "sold"  # stock out to a customer: negative
    RETURNED = "returned"  # a customer brought it back: positive
    ADJUSTED = "adjusted"  # a correction after a count: either sign
    WRITTEN_OFF = "written_off"  # expired, damaged or lost: negative


# Must list the same types as MovementType; the migration repeats both by hand
# and tests/test_stock_db.py checks they agree
MOVEMENT_TYPE_CHECK_SQL = "movement_type IN ('received', 'sold', 'returned', 'adjusted', 'written_off')"
MOVEMENT_SIGN_CHECK_SQL = (
    "(movement_type IN ('received', 'returned') AND quantity > 0)"
    " OR (movement_type IN ('sold', 'written_off') AND quantity < 0)"
    " OR (movement_type = 'adjusted' AND quantity <> 0)"
)
# A sold movement always says which sale line it was for, and only a sold one may
SALE_LINE_CHECK_SQL = "(movement_type = 'sold') = (sale_line_id IS NOT NULL)"
# A returned movement always says which return line it was for, and only a returned one may
RETURN_LINE_CHECK_SQL = "(movement_type = 'returned') = (return_line_id IS NOT NULL)"


def _uuid_pk() -> Mapped[uuid.UUID]:
    return mapped_column(Uuid, primary_key=True, default=uuid.uuid4, server_default=text("gen_random_uuid()"))


class StockReceipt(Base):
    """A delivery of stock: who it came from, when, and who received it.
    Never changed or deleted."""

    __tablename__ = "stock_receipts"
    __table_args__ = (
        CheckConstraint("length(trim(reference)) > 0", name="reference_not_blank"),
        CheckConstraint("length(trim(notes)) > 0", name="notes_not_blank"),
        # The supplier, if any, is in the receipt's pharmacy (NULL supplier: not checked)
        ForeignKeyConstraint(["supplier_id", "pharmacy_id"], ["suppliers.id", "suppliers.pharmacy_id"]),
        # The receiving user is in the receipt's pharmacy (and so the pharmacy exists)
        ForeignKeyConstraint(["received_by", "pharmacy_id"], ["users.id", "users.pharmacy_id"]),
        # For batches and movements to reference (receipt_id, pharmacy_id)
        UniqueConstraint("id", "pharmacy_id", name="uq_stock_receipts_id_pharmacy_id"),
        # Listing a pharmacy's receipts newest first, and by date range
        Index("ix_stock_receipts_pharmacy_id_received_at", "pharmacy_id", "received_at"),
    )

    id: Mapped[uuid.UUID] = _uuid_pk()
    pharmacy_id: Mapped[uuid.UUID] = mapped_column(Uuid)
    supplier_id: Mapped[uuid.UUID | None] = mapped_column(Uuid)
    # The supplier's invoice or delivery note number
    reference: Mapped[str | None] = mapped_column(String(100))
    received_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    received_by: Mapped[uuid.UUID] = mapped_column(Uuid)
    notes: Mapped[str | None] = mapped_column(String(1000))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class Batch(Base):
    """One batch of one product from one receipt. Never changed or deleted."""

    # Don't read created_at back after an INSERT. Fetching it (with RETURNING)
    # makes SQLAlchemy insert one row per statement; without it, all the rows
    # of a receipt or sale go in one statement. Nothing reads created_at right
    # after saving: responses are loaded again with a fresh query.
    __mapper_args__ = {"eager_defaults": False}

    __tablename__ = "batches"
    __table_args__ = (
        CheckConstraint("length(trim(batch_number)) > 0", name="batch_number_not_blank"),
        CheckConstraint("unit_cost_kobo >= 0", name="unit_cost_not_negative"),
        CheckConstraint("line_number >= 1", name="line_number_positive"),
        # The product is in the batch's pharmacy
        ForeignKeyConstraint(["product_id", "pharmacy_id"], ["products.id", "products.pharmacy_id"]),
        # The receipt is in the batch's pharmacy
        ForeignKeyConstraint(["receipt_id", "pharmacy_id"], ["stock_receipts.id", "stock_receipts.pharmacy_id"]),
        # For later tables (sale lines) to reference (batch_id, pharmacy_id)
        UniqueConstraint("id", "pharmacy_id", name="uq_batches_id_pharmacy_id"),
        # For stock_movements to reference (batch_id, product_id, pharmacy_id)
        UniqueConstraint("id", "product_id", "pharmacy_id", name="uq_batches_id_product_id_pharmacy_id"),
        # A product's batches, soonest expiry first (first expired, first out)
        Index("ix_batches_pharmacy_id_product_id_expiry_date", "pharmacy_id", "product_id", "expiry_date"),
        # A receipt's lines, in the order they were sent (also its index for
        # finding a receipt's batches)
        UniqueConstraint("receipt_id", "line_number", name="uq_batches_receipt_id_line_number"),
    )

    id: Mapped[uuid.UUID] = _uuid_pk()
    pharmacy_id: Mapped[uuid.UUID] = mapped_column(Uuid)
    product_id: Mapped[uuid.UUID] = mapped_column(Uuid)
    receipt_id: Mapped[uuid.UUID] = mapped_column(Uuid)
    # This batch's position in its receipt, from 1: keeps the lines in the
    # order they were sent (they share created_at, and ids are random)
    line_number: Mapped[int] = mapped_column(Integer)
    batch_number: Mapped[str] = mapped_column(String(50))
    # None for products that don't expire
    expiry_date: Mapped[date | None] = mapped_column(Date)
    unit_cost_kobo: Mapped[int] = mapped_column(Integer)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class StockMovement(Base):
    """One row of the stock ledger. Never changed or deleted: a correction is
    a new movement. Stock on hand is the sum of quantity."""

    # Don't read created_at back after an INSERT. Fetching it (with RETURNING)
    # makes SQLAlchemy insert one row per statement; without it, all the rows
    # of a receipt or sale go in one statement. Nothing reads created_at right
    # after saving: responses are loaded again with a fresh query.
    __mapper_args__ = {"eager_defaults": False}

    __tablename__ = "stock_movements"
    __table_args__ = (
        CheckConstraint(MOVEMENT_TYPE_CHECK_SQL, name="movement_type_valid"),
        CheckConstraint("quantity <> 0", name="quantity_not_zero"),
        CheckConstraint(MOVEMENT_SIGN_CHECK_SQL, name="quantity_sign_matches_type"),
        CheckConstraint("length(trim(reason)) > 0", name="reason_not_blank"),
        CheckConstraint(SALE_LINE_CHECK_SQL, name="sale_line_only_for_sold"),
        CheckConstraint(RETURN_LINE_CHECK_SQL, name="return_line_only_for_returned"),
        # The batch belongs to this movement's product AND pharmacy
        ForeignKeyConstraint(
            ["batch_id", "product_id", "pharmacy_id"],
            ["batches.id", "batches.product_id", "batches.pharmacy_id"],
        ),
        # The receipt, if any, is in the movement's pharmacy
        ForeignKeyConstraint(["receipt_id", "pharmacy_id"], ["stock_receipts.id", "stock_receipts.pharmacy_id"]),
        # The user who recorded it is in the movement's pharmacy
        ForeignKeyConstraint(["created_by", "pharmacy_id"], ["users.id", "users.pharmacy_id"]),
        # The sale line, if any, is for this movement's product and pharmacy
        ForeignKeyConstraint(
            ["sale_line_id", "product_id", "pharmacy_id"],
            ["sale_lines.id", "sale_lines.product_id", "sale_lines.pharmacy_id"],
        ),
        # The return line, if any, is for this movement's product and pharmacy
        ForeignKeyConstraint(
            ["return_line_id", "product_id", "pharmacy_id"],
            ["return_lines.id", "return_lines.product_id", "return_lines.pharmacy_id"],
        ),
        # Stock on hand per product, and per batch
        Index("ix_stock_movements_pharmacy_id_product_id", "pharmacy_id", "product_id"),
        # The ledger view: a pharmacy's movements newest first, and by date range
        Index("ix_stock_movements_pharmacy_id_created_at", "pharmacy_id", "created_at"),
        Index("ix_stock_movements_batch_id", "batch_id"),
        # Which batches a sale line was taken from
        Index("ix_stock_movements_sale_line_id", "sale_line_id"),
        # Which batches a return line put stock back into
        Index("ix_stock_movements_return_line_id", "return_line_id"),
    )

    id: Mapped[uuid.UUID] = _uuid_pk()
    pharmacy_id: Mapped[uuid.UUID] = mapped_column(Uuid)
    product_id: Mapped[uuid.UUID] = mapped_column(Uuid)
    batch_id: Mapped[uuid.UUID] = mapped_column(Uuid)
    movement_type: Mapped[str] = mapped_column(String(20))
    # Positive adds stock, negative takes it away; never 0
    quantity: Mapped[int] = mapped_column(Integer)
    receipt_id: Mapped[uuid.UUID | None] = mapped_column(Uuid)
    reason: Mapped[str | None] = mapped_column(String(500))
    # The sale line this stock was sold on: set on sold movements, and only them
    sale_line_id: Mapped[uuid.UUID | None] = mapped_column(Uuid)
    # The return line this stock came back on: set on returned movements, and only them
    return_line_id: Mapped[uuid.UUID | None] = mapped_column(Uuid)
    created_by: Mapped[uuid.UUID] = mapped_column(Uuid)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
