"""The refund emails and when a refund was done (13-03)

Revision ID: 0021
Revises: 0020
Create Date: 2026-11-28 20:00:00.000000

`refund.processed` marks a payment `refunded` and writes `payment.refunded_at`; for a late payment
Razorpay returned by itself (never captured, 3.7 step 7) the row stays `failed` and only
`refunded_at` says the money went back. Two email kinds: `refund` (a Booking's refund is done) and
`money_returning` (a late payment's money is on its way back). The second has no Booking, so the
email names its payment: `email.payment_id`, and `email_subject_check` gives each kind its one
subject. A label is added to `email_kind` outside the transaction: a new label cannot be used in
the transaction that adds it (Postgres docs, `ALTER TYPE`). `payment` and `email` have rows, so the
new check is added `NOT VALID`, then validated, and the index is built `CONCURRENTLY`.
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0021"
down_revision: str | None = "0020"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

SUBJECT_0017 = """
    CASE kind
        WHEN 'organizer_decision' THEN organizer_profile_id IS NOT NULL AND booking_id IS NULL
        ELSE booking_id IS NOT NULL AND organizer_profile_id IS NULL
    END
"""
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
        op.execute("ALTER TYPE email_kind ADD VALUE IF NOT EXISTS 'refund'")
        op.execute("ALTER TYPE email_kind ADD VALUE IF NOT EXISTS 'money_returning'")
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.execute("ALTER TABLE payment ADD COLUMN refunded_at timestamptz")
    op.execute("ALTER TABLE email ADD COLUMN payment_id uuid")
    op.execute(
        "ALTER TABLE email ADD CONSTRAINT email_payment_id_fkey FOREIGN KEY (payment_id) "
        "REFERENCES payment (id) ON DELETE RESTRICT NOT VALID"
    )
    op.execute("ALTER TABLE email VALIDATE CONSTRAINT email_payment_id_fkey")
    op.execute("ALTER TABLE email DROP CONSTRAINT email_subject_check")
    op.execute(
        f"ALTER TABLE email ADD CONSTRAINT email_subject_check CHECK ({SUBJECT_0021}) NOT VALID"
    )
    op.execute("ALTER TABLE email VALIDATE CONSTRAINT email_subject_check")
    # The foreign key's check, as for the other subjects.
    with op.get_context().autocommit_block():
        op.execute(
            "CREATE INDEX CONCURRENTLY email_payment_id_idx ON email (payment_id) "
            "WHERE payment_id IS NOT NULL"
        )


def downgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '5s'")
    # A label cannot be removed from an enum: the type is made again without the two. Their
    # rows would have no kind, so a database that sent such emails cannot go back.
    op.execute(
        "DO $$ BEGIN IF EXISTS (SELECT 1 FROM email WHERE kind::text IN "
        "('refund', 'money_returning')) THEN RAISE EXCEPTION "
        "'refund emails exist: 0021 cannot be undone without losing them'; END IF; END $$"
    )
    op.execute("DROP INDEX email_payment_id_idx")
    op.execute("ALTER TABLE email DROP CONSTRAINT email_subject_check")
    op.execute("ALTER TABLE email DROP CONSTRAINT email_payment_id_fkey")
    op.execute("ALTER TABLE email DROP COLUMN payment_id")
    op.execute("ALTER TYPE email_kind RENAME TO email_kind_0021")
    op.execute("CREATE TYPE email_kind AS ENUM ('ticket', 'organizer_decision', 'reminder')")
    op.execute("ALTER TABLE email ALTER COLUMN kind TYPE email_kind USING kind::text::email_kind")
    op.execute("DROP TYPE email_kind_0021")
    op.execute(f"ALTER TABLE email ADD CONSTRAINT email_subject_check CHECK ({SUBJECT_0017})")
    op.execute("ALTER TABLE payment DROP COLUMN refunded_at")
