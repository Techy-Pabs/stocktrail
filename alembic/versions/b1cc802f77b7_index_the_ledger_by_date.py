"""index the stock ledger by pharmacy and date

Revision ID: b1cc802f77b7
Revises: 701ea86274db
Create Date: 2026-12-18

Slice I: GET /api/v1/stock/movements lists a pharmacy's ledger newest first
(ORDER BY created_at DESC), and its from_date and to_date filters are ranges
on created_at. Without an index PostgreSQL reads every one of the pharmacy's
movements and sorts them; with (pharmacy_id, created_at) it reads them
already in order, straight from the index, and stops at the page it needs.
The existing (pharmacy_id, product_id) index doesn't help here: it groups a
pharmacy's movements by product, not by time.

A plain CREATE INDEX blocks new movements (every sale and receipt) while it
builds. At this release the table is small enough that this takes well
under a second. On a large live table it would be built with CREATE INDEX
CONCURRENTLY instead, which can't run inside Alembic's transaction.
"""

from collections.abc import Sequence

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "b1cc802f77b7"
down_revision: str | Sequence[str] | None = "701ea86274db"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_index("ix_stock_movements_pharmacy_id_created_at", "stock_movements", ["pharmacy_id", "created_at"])


def downgrade() -> None:
    # Only an index: dropping it loses no data, so no guard is needed
    op.drop_index("ix_stock_movements_pharmacy_id_created_at", table_name="stock_movements")
