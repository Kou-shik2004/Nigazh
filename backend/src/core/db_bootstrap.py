"""Creates the three database roles and the database, as the master user (low-level 1, D38).

The master user only creates them: tables, privileges and triggers belong to the migrations.
Safe to run again.
Run once per deploy before the migrations: `python -m src.core.db_bootstrap`.
"""

import psycopg
from psycopg import sql

from src.core.config import CoreSettings

# One number for every process that bootstraps: two test workers never create a role at once.
BOOTSTRAP_LOCK_KEY = 4_815_162_342


def bootstrap(settings: CoreSettings) -> None:
    db = settings.db

    def connect(*, autocommit: bool = False) -> psycopg.Connection:
        return psycopg.connect(
            host=db.host,
            port=db.port,
            user=db.master_user,
            password=db.master_password.get_secret_value(),
            dbname="postgres",
            autocommit=autocommit,
        )

    with connect() as conn:  # one transaction: commits at the end of the block
        conn.execute(sql.SQL("SELECT pg_advisory_xact_lock({})").format(BOOTSTRAP_LOCK_KEY))
        for user, password in (
            (db.migration_user, db.migration_password),
            (db.app_user, db.app_password),
            (db.readonly_user, db.readonly_password),
        ):
            _upsert_role(conn, user, password.get_secret_value())
        # The role setting applies to every new connection of the app user, from any pool.
        app = sql.Identifier(db.app_user)
        conn.execute(
            sql.SQL("ALTER ROLE {} SET statement_timeout = {}").format(app, db.statement_timeout_ms)
        )
        conn.execute(
            sql.SQL("ALTER ROLE {} SET idle_in_transaction_session_timeout = {}").format(
                app, db.idle_in_transaction_timeout_ms
            )
        )
        missing = (
            conn.execute("SELECT 1 FROM pg_database WHERE datname = %s", (db.name,)).fetchone()
            is None
        )
    if missing:
        # CREATE DATABASE cannot run in a transaction block, and its owner role must be committed.
        with connect(autocommit=True) as creator:
            creator.execute(
                sql.SQL("CREATE DATABASE {} OWNER {}").format(
                    sql.Identifier(db.name), sql.Identifier(db.migration_user)
                )
            )


def _upsert_role(conn: psycopg.Connection, user: str, password: str) -> None:
    exists = conn.execute("SELECT 1 FROM pg_roles WHERE rolname = %s", (user,)).fetchone()
    verb = "ALTER" if exists else "CREATE"
    conn.execute(
        sql.SQL(f"{verb} ROLE {{}} LOGIN PASSWORD {{}}").format(sql.Identifier(user), password)
    )


if __name__ == "__main__":
    bootstrap(CoreSettings())
