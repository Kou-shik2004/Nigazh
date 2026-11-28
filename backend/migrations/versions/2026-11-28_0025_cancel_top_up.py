"""A cancelled Show tops up earlier partial refunds (13-14)

Revision ID: 0025
Revises: 0024
Create Date: 2026-11-28 23:50:00.000000

3.7 refund job step 1 (Koushik, 28 Nov): a ticket-price refund gets the rest of the payment as a
second refund of the same Razorpay payment, on the same row (a second round). The first refund's
Razorpay ID and amount move to `first_refund_id` and `first_refund_amount` when the round starts.
`payment_refund_total_check` keeps the two refunds within the payment (standard 04); `payment` has
rows, so it is added `NOT VALID`, then validated, as in 0020. The top-up email names its Booking,
so `email_subject_check`'s last branch covers it; its label is added outside the transaction (a
new label cannot be used in the transaction that adds it, as in 0021).
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0025"
down_revision: str | None = "0024"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

SUBJECT_0021 = """
    CASE kind
        WHEN 'organizer_decision' THEN
            organizer_profile_id IS NOT NULL AND booking_id IS NULL AND payment_id IS NULL
        WHEN 'money_returning' THEN
            payment_id IS NOT NULL AND booking_id IS NULL AND organizer_profile_id IS NULL
        ELSE booking_id IS NOT NULL AND organizer_profile_id IS NULL AND payment_id IS NULL
    END
"""


def upgrade() -> None:
    with op.get_context().autocommit_block():
        op.execute("ALTER TYPE email_kind ADD VALUE IF NOT EXISTS 'refund_top_up'")
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.execute("ALTER TABLE payment ADD COLUMN first_refund_id text")
    op.execute("ALTER TABLE payment ADD COLUMN first_refund_amount numeric(12,2)")
    op.execute(
        "ALTER TABLE payment ADD CONSTRAINT payment_refund_total_check "
        "CHECK (coalesce(first_refund_amount, 0) + coalesce(refund_amount, 0) <= amount) "
        "NOT VALID"
    )
    op.execute("ALTER TABLE payment VALIDATE CONSTRAINT payment_refund_total_check")


def downgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '5s'")
    # The first refund of a topped-up payment is kept only in these columns, and a label cannot
    # be removed from an enum while rows use it: a database that made a top-up cannot go back.
    op.execute(
        "DO $$ BEGIN IF EXISTS (SELECT 1 FROM payment WHERE first_refund_id IS NOT NULL) "
        "OR EXISTS (SELECT 1 FROM email WHERE kind::text = 'refund_top_up') THEN "
        "RAISE EXCEPTION 'top-up refunds exist: 0025 cannot be undone without losing them'; "
        "END IF; END $$"
    )
    op.execute("ALTER TABLE payment DROP CONSTRAINT payment_refund_total_check")
    op.execute("ALTER TABLE payment DROP COLUMN first_refund_amount")
    op.execute("ALTER TABLE payment DROP COLUMN first_refund_id")
    op.execute("ALTER TABLE email DROP CONSTRAINT email_subject_check")
    op.execute("ALTER TYPE email_kind RENAME TO email_kind_0025")
    op.execute(
        "CREATE TYPE email_kind AS ENUM ('ticket', 'organizer_decision', 'reminder', 'refund', "
        "'money_returning', 'refund_delayed', 'schedule_change')"
    )
    op.execute("ALTER TABLE email ALTER COLUMN kind TYPE email_kind USING kind::text::email_kind")
    op.execute("DROP TYPE email_kind_0025")
    op.execute(f"ALTER TABLE email ADD CONSTRAINT email_subject_check CHECK ({SUBJECT_0021})")
