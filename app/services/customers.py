"""Customers inside one pharmacy. Every function takes the pharmacy from the
caller (the logged in user), never from the request."""

import uuid
from typing import Any

from sqlalchemy import Select, or_, select
from sqlalchemy.orm import Session

from app.core.paging import like_pattern
from app.models import Customer


def customers_query(pharmacy_id: uuid.UUID, *, q: str | None = None, is_active: bool = True) -> Select:
    """The pharmacy's customers matching the filters (no order: the caller sorts).

    q is searched for in the full name, phone and email. Only active customers
    unless is_active=False (archived ones) is asked for.
    """
    query = select(Customer).where(Customer.pharmacy_id == pharmacy_id, Customer.is_active == is_active)
    if q:
        pattern = like_pattern(q)
        query = query.where(
            or_(
                Customer.full_name.ilike(pattern, escape="\\"),
                Customer.phone.ilike(pattern, escape="\\"),
                Customer.email.ilike(pattern, escape="\\"),
            )
        )
    return query


def get_pharmacy_customer(db: Session, pharmacy_id: uuid.UUID, customer_id: uuid.UUID) -> Customer | None:
    """The customer, only if they belong to this pharmacy (archived included)."""
    return db.scalar(select(Customer).where(Customer.id == customer_id, Customer.pharmacy_id == pharmacy_id))


def create_customer(db: Session, pharmacy_id: uuid.UUID, fields: dict[str, Any]) -> Customer:
    customer = Customer(pharmacy_id=pharmacy_id, **fields)
    db.add(customer)
    db.commit()
    db.refresh(customer)
    return customer


def update_customer(db: Session, customer: Customer, changes: dict[str, Any]) -> Customer:
    """Apply only the given changes. A value of None clears an optional field."""
    for name, value in changes.items():
        setattr(customer, name, value)
    db.commit()
    # Reloads updated_at, which the database trigger set
    db.refresh(customer)
    return customer
