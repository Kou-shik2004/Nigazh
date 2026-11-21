"""The indexes of GET /admin/actions: its order and each of its filters (03-04; 3.17, D9 code rule)

Revision ID: 0007
Revises: 0006
Create Date: 2026-11-21 23:00:00.000000

The list is newest first (`created_at`, `id`, both descending, which an index in ascending order
serves backwards) and filters by kind, Admin and target. Each filter's index ends with the order,
so a filtered page is read from the index in order with no sort. The target's index starts with
the type, so it serves the type alone and the type with an ID. Built `CONCURRENTLY` outside the
transaction (`migrations/README.md`): the table has rows by now.
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0007"
down_revision: str | None = "0006"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

INDEXES = {
    "admin_action_created_at_id_idx": "(created_at, id)",
    "admin_action_action_created_at_id_idx": "(action, created_at, id)",
    "admin_action_admin_id_created_at_id_idx": "(admin_id, created_at, id)",
    "admin_action_target_type_target_id_created_at_id_idx": (
        "(target_type, target_id, created_at, id)"
    ),
}


def upgrade() -> None:
    with op.get_context().autocommit_block():
        for name, columns in INDEXES.items():
            op.execute(f"CREATE INDEX CONCURRENTLY {name} ON admin_action {columns}")


def downgrade() -> None:
    with op.get_context().autocommit_block():
        for name in INDEXES:
            op.execute(f"DROP INDEX CONCURRENTLY {name}")
