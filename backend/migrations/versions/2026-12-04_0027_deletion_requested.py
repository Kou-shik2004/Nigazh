"""A person's own account deletion, asked for on the Account page (V1.1 03; 3.22, 3.12)

Revision ID: 0027
Revises: 0026
Create Date: 2026-12-04 12:00:00.000000

`deletion_requested_at` is when the person confirmed. From then on the auth step refuses the
account, and the erase job runs: our rows first, the Clerk user last. The column is nullable with
no default, so adding it changes only the table's description and rewrites no row.

The partial index serves the hourly finder of deletions that have not finished: a row leaves it
when the job erases its Clerk ID, so it holds only the few deletions in progress. Built
`CONCURRENTLY`, outside the transaction, as `migrations/README.md` says.
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0027"
down_revision: str | None = "0026"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.execute("ALTER TABLE account ADD COLUMN deletion_requested_at timestamptz")
    with op.get_context().autocommit_block():
        op.execute(
            "CREATE INDEX CONCURRENTLY account_deletion_requested_at_idx "
            "ON account (deletion_requested_at) "
            "WHERE deletion_requested_at IS NOT NULL AND clerk_user_id IS NOT NULL"
        )


def downgrade() -> None:
    with op.get_context().autocommit_block():
        op.execute("DROP INDEX CONCURRENTLY account_deletion_requested_at_idx")
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.execute("ALTER TABLE account DROP COLUMN deletion_requested_at")
