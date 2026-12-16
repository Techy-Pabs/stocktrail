"""make stock receipts immutable

Revision ID: e4b7c19d52a6
Revises: ac3cae25c9e2
Create Date: 2026-12-16

Batches and stock movements already refuse UPDATE and DELETE. This gives
stock_receipts the same protection, so who a delivery came from, when it
arrived and who received it can't be rewritten afterwards either.

It reuses refuse_change(), the function the previous migration created.
"""

from collections.abc import Sequence

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "e4b7c19d52a6"
down_revision: str | Sequence[str] | None = "ac3cae25c9e2"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # A row trigger, like the other two: TRUNCATE doesn't fire it, so the
    # tests can still empty the table between tests
    op.execute(
        """
        CREATE TRIGGER stock_receipts_immutable
        BEFORE UPDATE OR DELETE ON stock_receipts
        FOR EACH ROW EXECUTE FUNCTION refuse_change()
        """
    )


def downgrade() -> None:
    # Only the trigger: refuse_change() belongs to the previous migration,
    # whose own triggers still use it
    op.execute("DROP TRIGGER stock_receipts_immutable ON stock_receipts")
