"""The index of the Admin's list of Organizer profiles (03-03; 3.17, D9 code rule)

Revision ID: 0006
Revises: 0005
Create Date: 2026-11-21 22:10:00.000000

`GET /admin/organizer-profiles` filters by status and orders by `applied_at` and `id`. The table
has rows by now (0004 ran in the development database), so the index is built `CONCURRENTLY`,
outside the transaction, as `migrations/README.md` says.
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0006"
down_revision: str | None = "0005"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    with op.get_context().autocommit_block():
        op.execute(
            "CREATE INDEX CONCURRENTLY organizer_profile_status_applied_at_id_idx "
            "ON organizer_profile (status, applied_at, id)"
        )


def downgrade() -> None:
    with op.get_context().autocommit_block():
        op.execute("DROP INDEX CONCURRENTLY organizer_profile_status_applied_at_id_idx")
