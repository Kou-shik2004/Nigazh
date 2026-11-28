"""Job 7's marker for asking Razorpay about a pending refund (13-05)

Revision ID: 0023
Revises: 0022
Create Date: 2026-11-28 23:00:00.000000

`refund_checked_at` is when the cancel finder last queued a check of the refund Razorpay holds as
pending: the first check comes 1 hour after `gateway_refund_at`, then one a day (3.7 step 3, 3.14
job 7). A refund made again after a refusal starts with no check, so the refusal clears it.
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0023"
down_revision: str | None = "0022"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.execute("ALTER TABLE payment ADD COLUMN refund_checked_at timestamptz")


def downgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.execute("ALTER TABLE payment DROP COLUMN refund_checked_at")
