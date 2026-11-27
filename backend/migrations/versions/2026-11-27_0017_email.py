"""The email outbox: the `email` table and its two types (10-02; 3.20, 3.14 jobs 5, 6, LL 1)

Revision ID: 0017
Revises: 0016
Create Date: 2026-11-27 20:00:00.000000

One row per logical email, written in the caller's transaction (low-level 4): a Booking's ticket
email in the settle, an Organizer's decision in approve and reject, a reminder by job 8.
`dedupe_key` is the logical email (`ticket:<booking>`, `reminder:<booking>`,
`organizer_decision:<admin action>`: each decision, as a profile can be decided again), unique, so
a second write of the same email adds nothing.

Status (standard 06, "A side effect that must happen once"): `ready` until claimed; `sending`
while a send task holds it (`next_attempt_at` is then the end of its lease: past it, the task is
taken as lost and the finder claims the row again); `sent` with `sent_at`; `failed` with its
reason (`unavailable` is taken again by the finder while rounds are left, `refused` is final);
`cancelled` when the email no longer applies (its Booking was cancelled before the send, 3.19;
the person's account was deleted, job 11), with its reason.

The person and the subject of the email are references, not copies: the send reads the current
address and the current Show (3.14, every task reads current state), so the address is never
stored twice (C6). The table is new and empty, so its indexes are plain `CREATE INDEX`.
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0017"
down_revision: str | None = "0016"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.execute("CREATE TYPE email_kind AS ENUM ('ticket', 'organizer_decision', 'reminder')")
    op.execute(
        "CREATE TYPE email_status AS ENUM ('ready', 'sending', 'sent', 'failed', 'cancelled')"
    )
    op.execute(
        """
        CREATE TABLE email (
            id uuid NOT NULL DEFAULT gen_random_uuid(),
            kind email_kind NOT NULL,
            account_id uuid NOT NULL,
            booking_id uuid,
            organizer_profile_id uuid,
            dedupe_key text NOT NULL,
            -- 3.20: 1 ticket, 2 the Organizer's decision, 3 reminder; the claim takes 1 first.
            priority smallint NOT NULL,
            status email_status NOT NULL DEFAULT 'ready',
            -- Rounds of the send task this row has had (each round is up to 5 tries, 3.14).
            tries smallint NOT NULL DEFAULT 0,
            next_attempt_at timestamptz NOT NULL DEFAULT now(),
            sent_at timestamptz,
            failure_reason text,
            created_at timestamptz NOT NULL DEFAULT now(),
            updated_at timestamptz NOT NULL DEFAULT now(),
            CONSTRAINT email_pkey PRIMARY KEY (id),
            CONSTRAINT email_dedupe_key_key UNIQUE (dedupe_key),
            CONSTRAINT email_account_id_fkey FOREIGN KEY (account_id)
                REFERENCES account (id) ON DELETE RESTRICT,
            CONSTRAINT email_booking_id_fkey FOREIGN KEY (booking_id)
                REFERENCES booking (id) ON DELETE RESTRICT,
            CONSTRAINT email_organizer_profile_id_fkey FOREIGN KEY (organizer_profile_id)
                REFERENCES organizer_profile (id) ON DELETE RESTRICT,
            CONSTRAINT email_priority_check CHECK (priority BETWEEN 1 AND 3),
            CONSTRAINT email_tries_check CHECK (tries >= 0),
            -- Each kind names its subject, and only its own.
            CONSTRAINT email_subject_check CHECK (
                CASE kind
                    WHEN 'organizer_decision' THEN
                        organizer_profile_id IS NOT NULL AND booking_id IS NULL
                    ELSE booking_id IS NOT NULL AND organizer_profile_id IS NULL
                END
            ),
            CONSTRAINT email_sent_at_check CHECK ((status = 'sent') = (sent_at IS NOT NULL)),
            CONSTRAINT email_failure_reason_check CHECK (
                (status IN ('failed', 'cancelled')) = (failure_reason IS NOT NULL)
            )
        )
        """
    )
    # The claim's order among the rows it may take (job 6 and the send after a write).
    op.execute(
        "CREATE INDEX email_priority_next_attempt_at_idx ON email (priority, next_attempt_at) "
        "WHERE status IN ('ready', 'sending', 'failed')"
    )
    # Today's count against the daily cap (3.20).
    op.execute("CREATE INDEX email_sent_at_idx ON email (sent_at) WHERE status = 'sent'")
    # The foreign keys' checks, and job 11's "cancel unsent emails to this person".
    op.execute("CREATE INDEX email_account_id_idx ON email (account_id)")
    op.execute(
        "CREATE INDEX email_booking_id_idx ON email (booking_id) WHERE booking_id IS NOT NULL"
    )
    op.execute(
        "CREATE INDEX email_organizer_profile_id_idx ON email (organizer_profile_id) "
        "WHERE organizer_profile_id IS NOT NULL"
    )
    op.execute(
        "CREATE TRIGGER email_set_updated_at BEFORE UPDATE ON email "
        "FOR EACH ROW EXECUTE FUNCTION set_updated_at()"
    )


def downgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.execute("DROP TABLE email")
    op.execute("DROP TYPE email_status")
    op.execute("DROP TYPE email_kind")
