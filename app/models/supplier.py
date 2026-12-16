import uuid
from datetime import datetime

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    FetchedValue,
    ForeignKey,
    Index,
    String,
    UniqueConstraint,
    Uuid,
    func,
    text,
    true,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base


class Supplier(Base):
    """A company a pharmacy buys stock from. Never deleted, only archived
    (is_active=False), because stock deliveries will point at it."""

    __tablename__ = "suppliers"
    __table_args__ = (
        CheckConstraint("length(trim(name)) > 0", name="name_not_blank"),
        # Emails are compared exactly, so they are stored lowercase
        CheckConstraint("email = lower(email)", name="email_lowercase"),
        # See the same constraint on products: lets later tables (deliveries)
        # use a composite foreign key that keeps them in the same pharmacy
        UniqueConstraint("id", "pharmacy_id", name="uq_suppliers_id_pharmacy_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        Uuid, primary_key=True, default=uuid.uuid4, server_default=text("gen_random_uuid()")
    )
    # RESTRICT: a pharmacy can't be deleted while it has suppliers. Covered by
    # the unique name index below, which starts with pharmacy_id.
    pharmacy_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("pharmacies.id", ondelete="RESTRICT"))
    name: Mapped[str] = mapped_column(String(200))
    phone: Mapped[str | None] = mapped_column(String(30))
    email: Mapped[str | None] = mapped_column(String(254))
    address: Mapped[str | None] = mapped_column(String(500))
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, server_default=true())
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    # Set by the set_updated_at() trigger on every UPDATE (see the migration)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), server_onupdate=FetchedValue()
    )


# A supplier's name is unique within a pharmacy, ignoring case: "Emzor" and
# "EMZOR" are the same supplier. Defined after the class because it indexes
# an expression (lower(name)) built from the column.
Index(
    "uq_suppliers_pharmacy_id_lower_name",
    Supplier.pharmacy_id,
    func.lower(Supplier.name),
    unique=True,
)
