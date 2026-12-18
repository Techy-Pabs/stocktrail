"""Returns: goods a customer brought back from a sale, and the refund. Never
changed or deleted (see the migration's triggers). Money totals are BIGINTs,
for the reason given in app/models/sale.py."""

import uuid
from datetime import datetime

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


def _uuid_pk() -> Mapped[uuid.UUID]:
    return mapped_column(Uuid, primary_key=True, default=uuid.uuid4, server_default=text("gen_random_uuid()"))


class SaleReturn(Base):
    """One return of goods from one sale."""

    __tablename__ = "sale_returns"
    __table_args__ = (
        CheckConstraint("length(trim(reason)) > 0", name="reason_not_blank"),
        CheckConstraint("refund_total_kobo >= 0", name="refund_total_not_negative"),
        # The sale is in the return's pharmacy
        ForeignKeyConstraint(["sale_id", "pharmacy_id"], ["sales.id", "sales.pharmacy_id"]),
        # The user who processed it is in the return's pharmacy (and so the pharmacy exists)
        ForeignKeyConstraint(["processed_by", "pharmacy_id"], ["users.id", "users.pharmacy_id"]),
        # For return_lines to reference (return_id, pharmacy_id)
        UniqueConstraint("id", "pharmacy_id", name="uq_sale_returns_id_pharmacy_id"),
        # For return_lines to reference (return_id, sale_id)
        UniqueConstraint("id", "sale_id", name="uq_sale_returns_id_sale_id"),
        # Listing a pharmacy's returns newest first, and by date range
        Index("ix_sale_returns_pharmacy_id_returned_at", "pharmacy_id", "returned_at"),
    )

    id: Mapped[uuid.UUID] = _uuid_pk()
    pharmacy_id: Mapped[uuid.UUID] = mapped_column(Uuid)
    sale_id: Mapped[uuid.UUID] = mapped_column(Uuid)
    processed_by: Mapped[uuid.UUID] = mapped_column(Uuid)
    # Always the database's clock: never sent by the client
    returned_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    reason: Mapped[str] = mapped_column(String(500))
    refund_total_kobo: Mapped[int] = mapped_column(BigInteger)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class ReturnLine(Base):
    """How much of one sale line came back, and its refund."""

    __tablename__ = "return_lines"
    __table_args__ = (
        CheckConstraint("line_number >= 1", name="line_number_positive"),
        CheckConstraint("quantity > 0", name="quantity_positive"),
        CheckConstraint("refund_kobo >= 0", name="refund_not_negative"),
        # The return is in the line's pharmacy
        ForeignKeyConstraint(["return_id", "pharmacy_id"], ["sale_returns.id", "sale_returns.pharmacy_id"]),
        # The sale line is in the line's pharmacy and sold this line's product
        ForeignKeyConstraint(
            ["sale_line_id", "product_id", "pharmacy_id"],
            ["sale_lines.id", "sale_lines.product_id", "sale_lines.pharmacy_id"],
        ),
        # With the next key: the sale line belongs to the sale being returned
        # (the line's sale_id is both its return's sale and its sale line's sale).
        # Named in full: the naming convention would repeat the names above.
        ForeignKeyConstraint(
            ["return_id", "sale_id"],
            ["sale_returns.id", "sale_returns.sale_id"],
            name="fk_return_lines_return_id_sale_id_sale_returns",
        ),
        ForeignKeyConstraint(
            ["sale_line_id", "sale_id"],
            ["sale_lines.id", "sale_lines.sale_id"],
            name="fk_return_lines_sale_line_id_sale_id_sale_lines",
        ),
        # A return's lines in order (also its index for finding a return's lines)
        UniqueConstraint("return_id", "line_number", name="uq_return_lines_return_id_line_number"),
        UniqueConstraint("id", "pharmacy_id", name="uq_return_lines_id_pharmacy_id"),
        # For stock_movements to reference (return_line_id, product_id, pharmacy_id)
        UniqueConstraint("id", "product_id", "pharmacy_id", name="uq_return_lines_id_product_id_pharmacy_id"),
        # How much of a sale line has already come back
        Index("ix_return_lines_sale_line_id", "sale_line_id"),
    )

    id: Mapped[uuid.UUID] = _uuid_pk()
    pharmacy_id: Mapped[uuid.UUID] = mapped_column(Uuid)
    return_id: Mapped[uuid.UUID] = mapped_column(Uuid)
    # The sale being returned: the return's sale, and the sale line's too
    sale_id: Mapped[uuid.UUID] = mapped_column(Uuid)
    line_number: Mapped[int] = mapped_column(Integer)
    sale_line_id: Mapped[uuid.UUID] = mapped_column(Uuid)
    product_id: Mapped[uuid.UUID] = mapped_column(Uuid)
    quantity: Mapped[int] = mapped_column(Integer)
    # quantity x the sale line's unit_price_kobo (the price paid, not today's)
    refund_kobo: Mapped[int] = mapped_column(BigInteger)
