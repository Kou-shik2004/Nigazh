"""The admin_action table, which the app may only add to and read (03-03; low-level 1, 3.4)

Revision ID: 0005
Revises: 0004
Create Date: 2026-11-21 22:00:00.000000

One row per Admin action, any kind (Koushik: "every Admin action"): approving or rejecting an
Organizer first, later suspending, cancelling, editing and the rest. A row names its target by type
and ID, because the actions act on different tables; `changes` keeps the old and new value of each
field the action changed, never a secret. The database enforces "only added": the app user gets
`INSERT` and `SELECT` and nothing else, so a bug or an injection cannot rewrite the history.
The table is new and empty, so it needs no `CONCURRENTLY` here; `GET /admin/actions` adds its
indexes in 03-04.
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0005"
down_revision: str | None = "0004"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.execute(
        """
        CREATE TABLE admin_action (
            id uuid NOT NULL DEFAULT gen_random_uuid(),
            admin_id uuid NOT NULL,
            action text NOT NULL,
            target_type text NOT NULL,
            target_id uuid NOT NULL,
            changes jsonb NOT NULL,
            created_at timestamptz NOT NULL DEFAULT now(),
            updated_at timestamptz NOT NULL DEFAULT now(),
            CONSTRAINT admin_action_pkey PRIMARY KEY (id),
            CONSTRAINT admin_action_admin_id_fkey FOREIGN KEY (admin_id)
                REFERENCES account (id) ON DELETE RESTRICT
        )
        """
    )
    # Every table has the trigger (low-level 1), although no row is ever updated.
    op.execute(
        "CREATE TRIGGER admin_action_set_updated_at BEFORE UPDATE ON admin_action "
        "FOR EACH ROW EXECUTE FUNCTION set_updated_at()"
    )
    # The default privileges gave the app user all four; this table keeps only two (3.4).
    op.execute("REVOKE UPDATE, DELETE ON admin_action FROM concert_app")


def downgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.execute("DROP TABLE admin_action")
