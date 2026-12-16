"""Suppliers inside one pharmacy. Every function takes the pharmacy from the
caller (the logged in user), never from the request."""

import uuid
from typing import Any

from sqlalchemy import Select, func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.paging import like_pattern
from app.models import Supplier

# The unique index on (pharmacy_id, lower(name)); PostgreSQL reports it as the
# constraint when two suppliers in one pharmacy would share a name
NAME_UNIQUE_INDEX = "uq_suppliers_pharmacy_id_lower_name"

DUPLICATE_NAME_MESSAGE = "Your pharmacy already has a supplier with this name"


class DuplicateSupplierName(Exception):
    def __init__(self, existing_id: uuid.UUID | None = None):
        # The other supplier with this name, when known, so the client can show it
        self.existing_id = existing_id
        super().__init__(DUPLICATE_NAME_MESSAGE)


def suppliers_query(pharmacy_id: uuid.UUID, *, q: str | None = None, is_active: bool = True) -> Select:
    """The pharmacy's suppliers matching the filters (no order: the caller sorts).

    Only active suppliers unless is_active=False (archived ones) is asked for.
    """
    query = select(Supplier).where(Supplier.pharmacy_id == pharmacy_id, Supplier.is_active == is_active)
    if q:
        query = query.where(Supplier.name.ilike(like_pattern(q), escape="\\"))
    return query


def get_pharmacy_supplier(db: Session, pharmacy_id: uuid.UUID, supplier_id: uuid.UUID) -> Supplier | None:
    """The supplier, only if it belongs to this pharmacy (archived included)."""
    return db.scalar(select(Supplier).where(Supplier.id == supplier_id, Supplier.pharmacy_id == pharmacy_id))


def _check_name_free(db: Session, pharmacy_id: uuid.UUID, name: str, except_id=None) -> None:
    # The same comparison as the unique index: lower(name), in this pharmacy,
    # archived suppliers included
    existing = db.scalar(
        select(Supplier).where(Supplier.pharmacy_id == pharmacy_id, func.lower(Supplier.name) == name.lower())
    )
    if existing is not None and existing.id != except_id:
        raise DuplicateSupplierName(existing.id)


def _commit(db: Session) -> None:
    """Commit, turning a name clash caught by the unique index into DuplicateSupplierName.

    The check before saving covers the usual case; the index catches two
    requests saving the same name at the same moment.
    """
    try:
        db.commit()
    except IntegrityError as error:
        db.rollback()
        diag = getattr(error.orig, "diag", None)
        if getattr(diag, "constraint_name", None) == NAME_UNIQUE_INDEX:
            raise DuplicateSupplierName from None
        raise


def create_supplier(db: Session, pharmacy_id: uuid.UUID, fields: dict[str, Any]) -> Supplier:
    _check_name_free(db, pharmacy_id, fields["name"])
    supplier = Supplier(pharmacy_id=pharmacy_id, **fields)
    db.add(supplier)
    _commit(db)
    db.refresh(supplier)
    return supplier


def update_supplier(db: Session, supplier: Supplier, changes: dict[str, Any]) -> Supplier:
    """Apply only the given changes. A value of None clears an optional field."""
    if "name" in changes:
        _check_name_free(db, supplier.pharmacy_id, changes["name"], except_id=supplier.id)
    for name, value in changes.items():
        setattr(supplier, name, value)
    _commit(db)
    # Reloads updated_at, which the database trigger set
    db.refresh(supplier)
    return supplier
