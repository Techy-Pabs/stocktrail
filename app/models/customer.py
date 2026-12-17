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


class Customer(Base):
    """Someone a pharmacy sells to. Never deleted, only archived
    (is_active=False), because sales point at them.

    Contact details only, on purpose: there is no notes field, because
    Stocktrail must not store medical or prescription information.
    """

    __tablename__ = "customers"
    __table_args__ = (
        CheckConstraint("length(trim(full_name)) > 0", name="full_name_not_blank"),
        # Emails are compared exactly, so they are stored lowercase
        CheckConstraint("email = lower(email)", name="email_lowercase"),
        # Lets sales reference (customer_id, pharmacy_id)
        UniqueConstraint("id", "pharmacy_id", name="uq_customers_id_pharmacy_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        Uuid, primary_key=True, default=uuid.uuid4, server_default=text("gen_random_uuid()")
    )
    # RESTRICT: a pharmacy can't be deleted while it has customers. Covered by
    # the name index below, which starts with pharmacy_id.
    pharmacy_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("pharmacies.id", ondelete="RESTRICT"))
    full_name: Mapped[str] = mapped_column(String(200))
    phone: Mapped[str | None] = mapped_column(String(30))
    email: Mapped[str | None] = mapped_column(String(254))
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, server_default=true())
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    # Set by the set_updated_at() trigger on every UPDATE (see the migration)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), server_onupdate=FetchedValue()
    )


# Searching and sorting a pharmacy's customers by name, ignoring case. Not
# unique: two customers can share a name. Defined after the class because it
# indexes an expression (lower(full_name)) built from the column.
Index("ix_customers_pharmacy_id_lower_full_name", Customer.pharmacy_id, func.lower(Customer.full_name))
