"""The Show's Poster (10-08; 3.18)

Revision ID: 0018
Revises: 0017
Create Date: 2026-11-28 01:00:00.000000

`poster_id` names both stored files (`posters/<poster_id>-1200.webp` and `-400.webp`); null means
no Poster. Adding a nullable column with no default changes only the catalog, so it does not
rewrite the table. No index: only the weekly cleanup searches by it, on a small table.
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0018"
down_revision: str | None = "0017"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.execute("ALTER TABLE show ADD COLUMN poster_id uuid")


def downgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.execute("ALTER TABLE show DROP COLUMN poster_id")
