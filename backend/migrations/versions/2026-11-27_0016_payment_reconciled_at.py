"""The reconciliation finder's marker and index on `payment` (09-06; 3.7 step 5, 3.14 job 2)

Revision ID: 0016
Revises: 0015
Create Date: 2026-11-27 18:00:00.000000

`reconciled_at` is when the finder last queued a settle for the row: null means never, so a new
row comes first, and the oldest marker goes first after it, so with more due rows than the batch
limit every row is still reached over runs (3.14). Adding a nullable column with no default
changes only the catalog, so it does not rewrite the table.

The index holds only the rows in the middle of a payment (`created`, or `paid` with no confirmed
capture), in the finder's order, so it stays small however many payments have ended. Postgres
proves that the finder's condition (which adds "older than 2 minutes" to `created`) lies inside
this one: a scratch `EXPLAIN` on the development database used it (27 Nov). `payment` has rows by
now, so the index is built `CONCURRENTLY`, outside the migration's transaction (as 0010).
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0016"
down_revision: str | None = "0015"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.execute("ALTER TABLE payment ADD COLUMN reconciled_at timestamptz")
    with op.get_context().autocommit_block():
        op.execute(
            "CREATE INDEX CONCURRENTLY payment_reconcile_idx "
            "ON payment (reconciled_at NULLS FIRST, created_at, id) "
            "WHERE status = 'created' OR (status = 'paid' AND captured_at IS NULL)"
        )


def downgrade() -> None:
    with op.get_context().autocommit_block():
        op.execute("DROP INDEX CONCURRENTLY payment_reconcile_idx")
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.execute("ALTER TABLE payment DROP COLUMN reconciled_at")
