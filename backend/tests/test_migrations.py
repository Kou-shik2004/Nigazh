from collections.abc import AsyncIterator

import asyncpg
import pytest
from structlog.testing import capture_logs

from src.core.config import CoreSettings
from src.core.db_bootstrap import bootstrap
from src.core.migrate import downgrade_base, upgrade_head
from tests.support import make_settings

FIRST_REVISION = "0001"


@pytest.fixture
def scratch_settings(worker_id: str) -> CoreSettings:
    """A database only this test migrates, so the worker's own database is never taken down."""
    return make_settings(
        worker_id,
        db_name=f"concert_scratch_{worker_id}",
        db={"statement_timeout_ms": 7000, "idle_in_transaction_timeout_ms": 11000},
    )


async def connect(settings: CoreSettings, role: str) -> asyncpg.Connection:
    db = settings.db
    return await asyncpg.connect(
        host=db.host,
        port=db.port,
        database=db.name,
        user=getattr(db, f"{role}_user"),
        password=getattr(db, f"{role}_password").get_secret_value(),
    )


async def drop_database(settings: CoreSettings) -> None:
    master = await asyncpg.connect(
        host=settings.db.host,
        port=settings.db.port,
        database="postgres",
        user=settings.db.master_user,
        password=settings.db.master_password.get_secret_value(),
    )
    await master.execute(f'DROP DATABASE IF EXISTS "{settings.db.name}" WITH (FORCE)')
    await master.close()


@pytest.fixture
async def migrated(scratch_settings: CoreSettings) -> AsyncIterator[CoreSettings]:
    await drop_database(scratch_settings)
    bootstrap(scratch_settings)
    await upgrade_head(scratch_settings)
    yield scratch_settings
    await drop_database(scratch_settings)


async def test_up_down_up_on_an_empty_database(scratch_settings: CoreSettings) -> None:
    await drop_database(scratch_settings)
    bootstrap(scratch_settings)

    async def function_exists() -> bool:
        conn = await connect(scratch_settings, "migration")
        try:
            return bool(
                await conn.fetchval("SELECT count(*) FROM pg_proc WHERE proname = 'set_updated_at'")
            )
        finally:
            await conn.close()

    await upgrade_head(scratch_settings)
    assert await function_exists() is True

    await downgrade_base(scratch_settings)
    assert await function_exists() is False

    await upgrade_head(scratch_settings)
    assert await function_exists() is True
    await drop_database(scratch_settings)


async def test_the_migration_step_logs_what_it_did(scratch_settings: CoreSettings) -> None:
    await drop_database(scratch_settings)
    bootstrap(scratch_settings)

    with capture_logs() as first:
        await upgrade_head(scratch_settings)
    with capture_logs() as second:
        await upgrade_head(scratch_settings)

    assert [e["event"] for e in first] == [f"migrated from none to {FIRST_REVISION}"]
    assert [e["event"] for e in second] == [f"up to date, version {FIRST_REVISION}"]
    await drop_database(scratch_settings)


async def test_the_app_user_cannot_create_tables_in_public(migrated: CoreSettings) -> None:
    conn = await connect(migrated, "app")

    with pytest.raises(asyncpg.InsufficientPrivilegeError):
        await conn.execute("CREATE TABLE intruder (id int)")
    await conn.close()


async def test_default_privileges_give_the_app_user_data_rights_and_read_only_only_reads(
    migrated: CoreSettings,
) -> None:
    owner = await connect(migrated, "migration")
    await owner.execute("CREATE TABLE probe (id int PRIMARY KEY, name text)")
    await owner.close()

    app = await connect(migrated, "app")
    await app.execute("INSERT INTO probe VALUES (1, 'a')")
    await app.execute("UPDATE probe SET name = 'b' WHERE id = 1")
    assert await app.fetchval("SELECT name FROM probe WHERE id = 1") == "b"
    await app.execute("DELETE FROM probe WHERE id = 1")
    await app.execute("INSERT INTO probe VALUES (2, 'c')")
    await app.close()

    readonly = await connect(migrated, "readonly")
    assert await readonly.fetchval("SELECT name FROM probe WHERE id = 2") == "c"
    for statement in (
        "INSERT INTO probe VALUES (3, 'x')",
        "UPDATE probe SET name = 'x'",
        "DELETE FROM probe",
    ):
        with pytest.raises(asyncpg.InsufficientPrivilegeError):
            await readonly.execute(statement)
    await readonly.close()


async def test_the_app_role_carries_the_timeouts_from_settings(migrated: CoreSettings) -> None:
    master = await asyncpg.connect(
        host=migrated.db.host,
        port=migrated.db.port,
        database="postgres",
        user=migrated.db.master_user,
        password=migrated.db.master_password.get_secret_value(),
    )
    config = await master.fetchval(
        "SELECT rolconfig FROM pg_roles WHERE rolname = $1", migrated.db.app_user
    )
    await master.close()

    assert sorted(config) == [
        "idle_in_transaction_session_timeout=11000",
        "statement_timeout=7000",
    ]


async def test_set_updated_at_trigger_sets_the_column_on_update(migrated: CoreSettings) -> None:
    owner = await connect(migrated, "migration")
    await owner.execute(
        "CREATE TABLE probe (id int PRIMARY KEY, name text, "
        "updated_at timestamptz NOT NULL DEFAULT '2000-01-01')"
    )
    await owner.execute(
        "CREATE TRIGGER probe_set_updated_at BEFORE UPDATE ON probe "
        "FOR EACH ROW EXECUTE FUNCTION set_updated_at()"
    )
    await owner.execute("INSERT INTO probe (id, name) VALUES (1, 'a')")

    await owner.execute("UPDATE probe SET name = 'b' WHERE id = 1")

    year = await owner.fetchval("SELECT extract(year FROM updated_at) FROM probe WHERE id = 1")
    assert year >= 2026  # the insert said 2000; only the trigger can have moved it
    await owner.close()


async def test_create_on_public_is_revoked_from_public_even_where_the_server_grants_it(
    scratch_settings: CoreSettings,
) -> None:
    """Postgres 15 and later give PUBLIC no CREATE on `public`; older servers did. Simulate that
    older default before the migration and check the migration takes it away."""
    await drop_database(scratch_settings)
    bootstrap(scratch_settings)
    owner = await connect(scratch_settings, "migration")
    await owner.execute("GRANT CREATE ON SCHEMA public TO PUBLIC")
    await owner.close()

    await upgrade_head(scratch_settings)

    app = await connect(scratch_settings, "app")
    with pytest.raises(asyncpg.InsufficientPrivilegeError):
        await app.execute("CREATE TABLE intruder (id int)")
    await app.close()
    await drop_database(scratch_settings)
