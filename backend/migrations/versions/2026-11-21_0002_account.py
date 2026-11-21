"""The account table and its role and status types (02-01; low-level 1, 3.4, 3.22)

Revision ID: 0002
Revises: 0001
Create Date: 2026-11-21 17:00:00.000000

One row per person who can sign in. Clerk keeps the password, the session and the verified email
(3.22), so none of them is a column here. `clerk_user_id`, `email` and `name` allow NULL because the
deletion job erases them in place (B12); Postgres lets any number of NULLs share a unique column.
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0002"
down_revision: str | None = "0001"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.execute("CREATE TYPE account_role AS ENUM ('buyer', 'organizer', 'admin')")
    op.execute("CREATE TYPE account_status AS ENUM ('active', 'suspended', 'deleted')")
    op.execute(
        """
        CREATE TABLE account (
            id uuid NOT NULL DEFAULT gen_random_uuid(),
            clerk_user_id text,
            email text,
            name text,
            role account_role NOT NULL DEFAULT 'buyer',
            status account_status NOT NULL DEFAULT 'active',
            created_at timestamptz NOT NULL DEFAULT now(),
            updated_at timestamptz NOT NULL DEFAULT now(),
            CONSTRAINT account_pkey PRIMARY KEY (id),
            -- The auth step's one indexed read per request (3.22).
            CONSTRAINT account_clerk_user_id_key UNIQUE (clerk_user_id)
        )
        """
    )
    op.execute(
        "CREATE TRIGGER account_set_updated_at BEFORE UPDATE ON account "
        "FOR EACH ROW EXECUTE FUNCTION set_updated_at()"
    )


def downgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.execute("DROP TABLE account")
    op.execute("DROP TYPE account_status")
    op.execute("DROP TYPE account_role")
