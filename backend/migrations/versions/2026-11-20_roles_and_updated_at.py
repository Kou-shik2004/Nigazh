"""Privileges for the app and read-only users, and the shared updated_at trigger function

Revision ID: 0001
Revises:
"""

from alembic import op

revision = "0001"
down_revision = None

WRITE = "SELECT, INSERT, UPDATE, DELETE"


def _quote(name: str) -> str:
    return op.get_bind().dialect.identifier_preparer.quote(name)


def upgrade() -> None:
    db = op.get_context().config.attributes["settings"].db
    app, readonly = _quote(db.app_user), _quote(db.readonly_user)
    op.execute("SET LOCAL lock_timeout = '5s'")
    # No effect on Postgres 15 and later (PUBLIC has no CREATE there); older ones need it.
    op.execute("REVOKE CREATE ON SCHEMA public FROM PUBLIC")
    # Tables the migration user creates from now on: the app reads and writes, read-only reads.
    op.execute(f"ALTER DEFAULT PRIVILEGES IN SCHEMA public GRANT {WRITE} ON TABLES TO {app}")
    op.execute(f"ALTER DEFAULT PRIVILEGES IN SCHEMA public GRANT SELECT ON TABLES TO {readonly}")
    # The one trigger of the app: no code path can forget to set updated_at (low-level 1).
    op.execute(
        """
        CREATE FUNCTION set_updated_at() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
            NEW.updated_at = now();
            RETURN NEW;
        END
        $$
        """
    )


def downgrade() -> None:
    db = op.get_context().config.attributes["settings"].db
    app, readonly = _quote(db.app_user), _quote(db.readonly_user)
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.execute("DROP FUNCTION set_updated_at()")
    # The role names are quoted by the dialect (`_quote`), so these f-strings hold no user input.
    op.execute(f"ALTER DEFAULT PRIVILEGES IN SCHEMA public REVOKE SELECT ON TABLES FROM {readonly}")  # noqa: S608
    op.execute(f"ALTER DEFAULT PRIVILEGES IN SCHEMA public REVOKE {WRITE} ON TABLES FROM {app}")
    # The upgrade's REVOKE is not undone: PUBLIC had no CREATE on Postgres 15 and later before it.
