"""The three users' privileges and the shared updated_at trigger function (low-level 1, D8 and D38)

Revision ID: 0001
Revises:
Create Date: 2026-11-21 10:39:08.487808

The users themselves are made by the master user before any migration (Compose's init script
locally, layer D on RDS); privileges live here because default privileges are stored per database,
so every database the migrations run on (the tests' too) gets the same ones.
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0001"
down_revision: str | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '5s'")
    # Nobody but the owner (the migration user) may create objects in `public`. Postgres 15 and
    # later already start this way; the line keeps it true on any server.
    op.execute("REVOKE CREATE ON SCHEMA public FROM PUBLIC")
    op.execute("GRANT USAGE ON SCHEMA public TO concert_app, concert_readonly")
    # Every table the migration user makes from now on: the app reads and writes rows, never the
    # schema; the read-only user only reads. Tables use UUID keys (D5), so no sequence privileges
    # are needed.
    op.execute(
        "ALTER DEFAULT PRIVILEGES FOR ROLE concert_migrator IN SCHEMA public "
        "GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO concert_app"
    )
    op.execute(
        "ALTER DEFAULT PRIVILEGES FOR ROLE concert_migrator IN SCHEMA public "
        "GRANT SELECT ON TABLES TO concert_readonly"
    )
    # The one trigger of the schema (D8): every table's BEFORE UPDATE trigger uses it, so no code
    # path can forget updated_at.
    op.execute(
        """
        CREATE FUNCTION set_updated_at() RETURNS trigger
        LANGUAGE plpgsql AS $$
        BEGIN
            NEW.updated_at = now();
            RETURN NEW;
        END;
        $$
        """
    )


def downgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.execute("DROP FUNCTION set_updated_at()")
    op.execute(
        "ALTER DEFAULT PRIVILEGES FOR ROLE concert_migrator IN SCHEMA public "
        "REVOKE SELECT ON TABLES FROM concert_readonly"
    )
    op.execute(
        "ALTER DEFAULT PRIVILEGES FOR ROLE concert_migrator IN SCHEMA public "
        "REVOKE SELECT, INSERT, UPDATE, DELETE ON TABLES FROM concert_app"
    )
    op.execute("REVOKE USAGE ON SCHEMA public FROM concert_app, concert_readonly")
    # CREATE is not given back to PUBLIC: on Postgres 15 and later PUBLIC never had it, so this is
    # the state before.
