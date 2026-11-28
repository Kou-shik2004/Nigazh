"""Indexes for the Admin's account and Show lists, from the index pass (13-13; 3.17, D9)

Revision ID: 0026
Revises: 0025
Create Date: 2026-11-29 12:00:00.000000

Read with `EXPLAIN (ANALYZE, BUFFERS)` on 52,000 accounts and 2,000 Shows: `GET /admin/accounts`
read the whole `account` table for every order and filter, and `GET /admin/shows` had no index for
its order. 3.17 asks for an index for every order and filter. Each index names the query it serves.

The tables have rows, so every index is built `CONCURRENTLY`, outside the transaction, as
`migrations/README.md` says.
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0026"
down_revision: str | None = "0025"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

INDEXES = {
    # `GET /admin/accounts`: newest sign-up first, ties by ID (read backwards).
    "account_created_at_id_idx": "account (created_at, id)",
    # The same list with `role`, and its count.
    "account_role_created_at_id_idx": "account (role, created_at, id)",
    # The same list with `status`, and its count.
    "account_status_created_at_id_idx": "account (status, created_at, id)",
    # The same list with `email`: text anywhere in the address (`ILIKE '%...%'`).
    "account_email_trgm_idx": "account USING gin (email public.gin_trgm_ops)",
    # `GET /admin/shows`: every Show by date, newest first, with or without its status filter.
    # `show_starts_at_id_published_idx` holds only published Shows, so it cannot serve this.
    "show_starts_at_id_idx": "show (starts_at, id)",
}


def upgrade() -> None:
    with op.get_context().autocommit_block():
        for name, on in INDEXES.items():
            op.execute(f"CREATE INDEX CONCURRENTLY {name} ON {on}")


def downgrade() -> None:
    with op.get_context().autocommit_block():
        for name in INDEXES:
            op.execute(f"DROP INDEX CONCURRENTLY {name}")
