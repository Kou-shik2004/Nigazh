"""Refused refunds: job 4's marker, the Admin's list and the "refund delayed" email (13-04)

Revision ID: 0022
Revises: 0021
Create Date: 2026-11-28 22:00:00.000000

`refund_queued_at` is when a finder last queued the refund task for the row (standard 06: a finder
with a batch limit marks what it handled); a due row is queued again only once the task looks lost.
`gateway_refund_at` is when Razorpay's refund was stored: a refund still pending 14 days after it
goes on the Admin's list (3.7 step 3), and job 7 asks about it 1 hour after (13-05).
`refund_sent_to_admin_at` is set by the refusal of the third retry (3.7 step 4): the row is on the
Admin's list until the Admin retries it. The new email kind `refund_delayed` names its Booking, so
`email_subject_check`'s last branch already covers it. The label is added outside the transaction,
as in 0021 (a new label cannot be used in the transaction that adds it).
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0022"
down_revision: str | None = "0021"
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
        op.execute("ALTER TYPE email_kind ADD VALUE IF NOT EXISTS 'refund_delayed'")
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.execute("ALTER TABLE payment ADD COLUMN refund_queued_at timestamptz")
    op.execute("ALTER TABLE payment ADD COLUMN gateway_refund_at timestamptz")
    op.execute("ALTER TABLE payment ADD COLUMN refund_sent_to_admin_at timestamptz")


def downgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '5s'")
    # A label cannot be removed from an enum: the type is made again without it. Its rows would
    # have no kind, so a database that wrote such an email cannot go back.
    op.execute(
        "DO $$ BEGIN IF EXISTS (SELECT 1 FROM email WHERE kind::text = 'refund_delayed') THEN "
        "RAISE EXCEPTION 'refund delayed emails exist: 0022 cannot be undone without losing "
        "them'; END IF; END $$"
    )
    op.execute("ALTER TABLE email DROP CONSTRAINT email_subject_check")
    op.execute("ALTER TYPE email_kind RENAME TO email_kind_0022")
    op.execute(
        "CREATE TYPE email_kind AS ENUM "
        "('ticket', 'organizer_decision', 'reminder', 'refund', 'money_returning')"
    )
    op.execute("ALTER TABLE email ALTER COLUMN kind TYPE email_kind USING kind::text::email_kind")
    op.execute("DROP TYPE email_kind_0022")
    op.execute(f"ALTER TABLE email ADD CONSTRAINT email_subject_check CHECK ({SUBJECT_0021})")
    op.execute("ALTER TABLE payment DROP COLUMN refund_sent_to_admin_at")
    op.execute("ALTER TABLE payment DROP COLUMN gateway_refund_at")
    op.execute("ALTER TABLE payment DROP COLUMN refund_queued_at")
