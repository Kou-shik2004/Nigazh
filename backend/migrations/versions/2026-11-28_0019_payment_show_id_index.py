"""The index of one Show's payments (11-04; low-level 2, the Organizer's sales and Buyer rows)

Revision ID: 0019
Revises: 0018
Create Date: 2026-11-28 12:00:00.000000

The sales numbers and the Buyer list read the payments of one Show, and `payment` had no index
that starts with `show_id`. The table has rows by now, so the index is built `CONCURRENTLY`,
outside the migration's transaction (as 0010).
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0019"
down_revision: str | None = "0018"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    with op.get_context().autocommit_block():
        op.execute("CREATE INDEX CONCURRENTLY payment_show_id_idx ON payment (show_id)")


def downgrade() -> None:
    with op.get_context().autocommit_block():
        op.execute("DROP INDEX CONCURRENTLY payment_show_id_idx")
