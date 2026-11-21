"""The organizer_profile table and its status type (03-02; low-level 1, 3.4, 3.22)

Revision ID: 0004
Revises: 0003
Create Date: 2026-11-21 21:00:00.000000

The details an Organizer sends for approval, one row per account. A rejected Organizer who applies
again changes the same row back to `pending` (3.4); the history of decisions is in `admin_action`
(03-03). `applied_at` is when the profile last became `pending`: the Admin's list is ordered by it,
so an application sent again joins the back of the queue. The fields beyond the status are plain
ones picked at build time (the design says only "the details an Organizer sends").
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0004"
down_revision: str | None = "0003"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.execute("CREATE TYPE profile_status AS ENUM ('pending', 'approved', 'rejected')")
    op.execute(
        """
        CREATE TABLE organizer_profile (
            id uuid NOT NULL DEFAULT gen_random_uuid(),
            account_id uuid NOT NULL,
            organization_name text NOT NULL,
            phone text NOT NULL,
            website text,
            about text NOT NULL,
            status profile_status NOT NULL DEFAULT 'pending',
            applied_at timestamptz NOT NULL DEFAULT now(),
            created_at timestamptz NOT NULL DEFAULT now(),
            updated_at timestamptz NOT NULL DEFAULT now(),
            CONSTRAINT organizer_profile_pkey PRIMARY KEY (id),
            -- One profile per account; also the Organizer's own read.
            CONSTRAINT organizer_profile_account_id_key UNIQUE (account_id),
            CONSTRAINT organizer_profile_account_id_fkey FOREIGN KEY (account_id)
                REFERENCES account (id) ON DELETE RESTRICT
        )
        """
    )
    op.execute(
        "CREATE TRIGGER organizer_profile_set_updated_at BEFORE UPDATE ON organizer_profile "
        "FOR EACH ROW EXECUTE FUNCTION set_updated_at()"
    )


def downgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.execute("DROP TABLE organizer_profile")
    op.execute("DROP TYPE profile_status")
