"""The date change email (13-07)

Revision ID: 0024
Revises: 0023
Create Date: 2026-11-28 23:30:00.000000

Job 10 (3.12): a date or time change after booking opens writes one `schedule_change` email per
confirmed Booking. It names its Booking, so `email_subject_check`'s last branch already covers it.
The label is added outside the transaction (a new label cannot be used in the transaction that
adds it, as in 0021).
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0024"
down_revision: str | None = "0023"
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
        op.execute("ALTER TYPE email_kind ADD VALUE IF NOT EXISTS 'schedule_change'")


def downgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '5s'")
    # A label cannot be removed from an enum: the type is made again without it. Its rows would
    # have no kind, so a database that wrote such an email cannot go back.
    op.execute(
        "DO $$ BEGIN IF EXISTS (SELECT 1 FROM email WHERE kind::text = 'schedule_change') THEN "
        "RAISE EXCEPTION 'date change emails exist: 0024 cannot be undone without losing "
        "them'; END IF; END $$"
    )
    op.execute("ALTER TABLE email DROP CONSTRAINT email_subject_check")
    op.execute("ALTER TYPE email_kind RENAME TO email_kind_0024")
    op.execute(
        "CREATE TYPE email_kind AS ENUM ('ticket', 'organizer_decision', 'reminder', 'refund', "
        "'money_returning', 'refund_delayed')"
    )
    op.execute("ALTER TABLE email ALTER COLUMN kind TYPE email_kind USING kind::text::email_kind")
    op.execute("DROP TYPE email_kind_0024")
    op.execute(f"ALTER TABLE email ADD CONSTRAINT email_subject_check CHECK ({SUBJECT_0021})")
