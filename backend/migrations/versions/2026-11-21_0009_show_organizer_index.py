"""The index of the Organizer's list of Shows (03-06; 3.17, D9 code rule)

Revision ID: 0009
Revises: 0008
Create Date: 2026-11-21 23:30:00.000000

`GET /organizer/shows` reads one Organizer's Shows, newest start first, the ID breaking ties. The
`show` table has rows by now (0008 ran in the development database), so the index is built
`CONCURRENTLY`, outside the transaction, as `migrations/README.md` says. Both columns after
`organizer_id` run the same way as the query's `ORDER BY starts_at DESC, id DESC`, which Postgres
reads backward, so no sort is needed.
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0009"
down_revision: str | None = "0008"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    with op.get_context().autocommit_block():
        op.execute(
            "CREATE INDEX CONCURRENTLY show_organizer_id_starts_at_id_idx "
            "ON show (organizer_id, starts_at, id)"
        )


def downgrade() -> None:
    with op.get_context().autocommit_block():
        op.execute("DROP INDEX CONCURRENTLY show_organizer_id_starts_at_id_idx")
