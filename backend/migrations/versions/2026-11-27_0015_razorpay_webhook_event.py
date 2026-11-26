"""The razorpay_webhook_event table: each Razorpay webhook event ID once (09-05; 3.7 step 4, 3.4)

Revision ID: 0015
Revises: 0014
Create Date: 2026-11-27 12:00:00.000000

The primary key is the `x-razorpay-event-id` header: Razorpay's docs say it is unique per event and
the same on every retry and replay of it, so a second delivery finds its row and answers 200 with
no job. Its own table, like Clerk's (0012): it belongs to `payments` and no other area writes it
(low-level 4). The table is new and empty, so it needs no `CONCURRENTLY`. The app user keeps all
four privileges: the cleanup of rows older than Razorpay's 24 hours of retries will need DELETE.
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0015"
down_revision: str | None = "0014"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.execute(
        """
        CREATE TABLE razorpay_webhook_event (
            event_id text NOT NULL,
            event_type text NOT NULL,
            created_at timestamptz NOT NULL DEFAULT now(),
            updated_at timestamptz NOT NULL DEFAULT now(),
            CONSTRAINT razorpay_webhook_event_pkey PRIMARY KEY (event_id)
        )
        """
    )
    op.execute(
        "CREATE TRIGGER razorpay_webhook_event_set_updated_at BEFORE UPDATE ON "
        "razorpay_webhook_event FOR EACH ROW EXECUTE FUNCTION set_updated_at()"
    )


def downgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.execute("DROP TABLE razorpay_webhook_event")
