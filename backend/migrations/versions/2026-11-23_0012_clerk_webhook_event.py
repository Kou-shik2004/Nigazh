"""The clerk_webhook_event table: each Clerk webhook event ID once (08-03; 3.22, 3.4)

Revision ID: 0012
Revises: 0011
Create Date: 2026-11-23 16:00:00.000000

The primary key is the `svix-id` header: every delivery attempt of one event carries the same one
(Clerk's docs), so a second delivery finds its row and answers 200 with no job. The table is new
and empty, so it needs no `CONCURRENTLY`. It belongs to `accounts` and no other area writes it
(low-level 4); the payment webhook gets its own table in B8. The app user keeps all four
privileges: the cleanup of rows older than Svix's retries will need DELETE.
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0012"
down_revision: str | None = "0011"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.execute(
        """
        CREATE TABLE clerk_webhook_event (
            event_id text NOT NULL,
            event_type text NOT NULL,
            created_at timestamptz NOT NULL DEFAULT now(),
            updated_at timestamptz NOT NULL DEFAULT now(),
            CONSTRAINT clerk_webhook_event_pkey PRIMARY KEY (event_id)
        )
        """
    )
    op.execute(
        "CREATE TRIGGER clerk_webhook_event_set_updated_at BEFORE UPDATE ON clerk_webhook_event "
        "FOR EACH ROW EXECUTE FUNCTION set_updated_at()"
    )


def downgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.execute("DROP TABLE clerk_webhook_event")
