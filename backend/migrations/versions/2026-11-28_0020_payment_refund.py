"""What the refund task writes on payment (13-02)

Revision ID: 0020
Revises: 0019
Create Date: 2026-11-28 18:00:00.000000

The refund task (job 3, 3.7 step 2) moves a payment to `refund_pending` and fixes its refund there:
`refund_amount` (rupees, as `amount`) and `refund_reason` (which rule gave the amount, 3.7: a
cancelled Show refunds everything, a Buyer's cancel and a date change the ticket prices), with
`refund_requested_at`. A rerun reads them, so it never works the amount out again.
`gateway_refund_id` is Razorpay's refund once it is made (a second run then asks for none).
`refund_refusals` counts Razorpay's refusals: it is part of the refund's idempotency key, so a try
after a refusal is a new request, and with `next_refund_at` it drives job 4's retries after 1 h,
6 h and 24 h (3.14). `payment` has rows, so the `CHECK` is added `NOT VALID`, then validated
(`migrations/README.md`); a constant default needs no table rewrite (Postgres 11 and later).
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0020"
down_revision: str | None = "0019"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# 3.7: the three paths that refund, each with its amount rule.
REFUND_REASONS = ("show_cancelled", "buyer_cancel", "schedule_change")


def upgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.execute("ALTER TABLE payment ADD COLUMN refund_amount numeric(12,2)")
    op.execute("ALTER TABLE payment ADD COLUMN refund_reason text")
    op.execute("ALTER TABLE payment ADD COLUMN refund_requested_at timestamptz")
    op.execute("ALTER TABLE payment ADD COLUMN gateway_refund_id text")
    op.execute("ALTER TABLE payment ADD COLUMN refund_refusals smallint NOT NULL DEFAULT 0")
    op.execute("ALTER TABLE payment ADD COLUMN next_refund_at timestamptz")
    reasons = ", ".join(f"'{reason}'" for reason in REFUND_REASONS)
    op.execute(
        "ALTER TABLE payment ADD CONSTRAINT payment_refund_reason_check "
        f"CHECK (refund_reason IN ({reasons})) NOT VALID"
    )
    op.execute("ALTER TABLE payment VALIDATE CONSTRAINT payment_refund_reason_check")


def downgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.execute("ALTER TABLE payment DROP CONSTRAINT payment_refund_reason_check")
    op.execute("ALTER TABLE payment DROP COLUMN next_refund_at")
    op.execute("ALTER TABLE payment DROP COLUMN refund_refusals")
    op.execute("ALTER TABLE payment DROP COLUMN gateway_refund_id")
    op.execute("ALTER TABLE payment DROP COLUMN refund_requested_at")
    op.execute("ALTER TABLE payment DROP COLUMN refund_reason")
    op.execute("ALTER TABLE payment DROP COLUMN refund_amount")
