"""Migrations: up, down, up; the three users' privileges; the shared trigger (01-04)."""

import json
import os
import subprocess
import sys
from collections.abc import AsyncIterator
from datetime import UTC, datetime

import asyncpg
import pytest
from structlog.testing import capture_logs

from tests.support import (
    BACKEND,
    MIGRATOR,
    SERVICES,
    TEST_CA,
    WORKER,
    connect_as,
    connect_as_master,
    connect_as_migrator,
    migrate,
    settings_env,
)

EMPTY = f"concert_migrations_{WORKER}"


@pytest.fixture
async def empty_database() -> AsyncIterator[str]:
    """A database with no migration applied, owned by the migration user like the real one."""
    master = await connect_as_master()
    try:
        await master.execute(f'DROP DATABASE IF EXISTS "{EMPTY}" WITH (FORCE)')
        await master.execute(f'CREATE DATABASE "{EMPTY}" OWNER {MIGRATOR}')
        yield EMPTY
        await master.execute(f'DROP DATABASE "{EMPTY}" WITH (FORCE)')
    finally:
        await master.close()


async def schema_state(database: str) -> tuple[str | None, bool, int]:
    """The recorded version, whether the trigger function exists, and the default privileges."""
    conn = await connect_as_migrator(database)
    try:
        has_version_table = await conn.fetchval("SELECT to_regclass('alembic_version') IS NOT NULL")
        version = None
        if has_version_table:
            version = await conn.fetchval("SELECT version_num FROM alembic_version")
        has_function = await conn.fetchval("SELECT to_regproc('set_updated_at') IS NOT NULL")
        default_privileges = await conn.fetchval("SELECT count(*) FROM pg_default_acl")
        return version, has_function, default_privileges
    finally:
        await conn.close()


async def test_up_down_up_on_an_empty_database(empty_database: str) -> None:
    # One default-privilege row: the migration user's tables in `public` (app and read-only in it).
    await migrate("upgrade", "head", database=empty_database)
    assert await schema_state(empty_database) == ("0026", True, 1)

    await migrate("downgrade", "base", database=empty_database)
    assert await schema_state(empty_database) == (None, False, 0)

    await migrate("upgrade", "head", database=empty_database)
    assert await schema_state(empty_database) == ("0026", True, 1)


async def account_objects(database: str) -> tuple[bool, list[str]]:
    conn = await connect_as_migrator(database)
    try:
        has_table = await conn.fetchval("SELECT to_regclass('account') IS NOT NULL")
        types = await conn.fetch(
            "SELECT typname FROM pg_type WHERE typname IN ('account_role', 'account_status') "
            "ORDER BY typname"
        )
        return has_table, [row["typname"] for row in types]
    finally:
        await conn.close()


async def test_0002_down_removes_the_account_table_and_its_types(empty_database: str) -> None:
    await migrate("upgrade", "head", database=empty_database)
    assert await account_objects(empty_database) == (True, ["account_role", "account_status"])

    await migrate("downgrade", "0001", database=empty_database)
    assert await account_objects(empty_database) == (False, [])

    await migrate("upgrade", "0002", database=empty_database)
    assert await account_objects(empty_database) == (True, ["account_role", "account_status"])


VENUES_AFTER_0003 = [
    ("Jawaharlal Nehru Stadium", "New Delhi"),
    ("NSCI Dome", "Mumbai"),
    ("Palace Grounds", "Bengaluru"),
]


async def venues(database: str) -> list[tuple[str, str]] | None:
    """The three Venues the test looks for, or None when there is no table."""
    conn = await connect_as_migrator(database)
    try:
        if not await conn.fetchval("SELECT to_regclass('venue') IS NOT NULL"):
            return None
        rows = await conn.fetch(
            "SELECT name, city FROM venue WHERE name IN ('Jawaharlal Nehru Stadium', 'NSCI Dome', "
            "'Palace Grounds') ORDER BY name"
        )
        count = await conn.fetchval("SELECT count(*) FROM venue")
        assert count == 16
        return [(row["name"], row["city"]) for row in rows]
    finally:
        await conn.close()


async def test_0003_up_inserts_the_venues_and_down_removes_the_table(empty_database: str) -> None:
    await migrate("upgrade", "head", database=empty_database)
    assert await venues(empty_database) == VENUES_AFTER_0003

    await migrate("downgrade", "0002", database=empty_database)
    assert await venues(empty_database) is None

    await migrate("upgrade", "head", database=empty_database)
    assert await venues(empty_database) == VENUES_AFTER_0003


async def profile_objects(database: str) -> tuple[bool, list[str]]:
    conn = await connect_as_migrator(database)
    try:
        has_table = await conn.fetchval("SELECT to_regclass('organizer_profile') IS NOT NULL")
        values = await conn.fetch(
            "SELECT e.enumlabel FROM pg_enum e JOIN pg_type t ON t.oid = e.enumtypid "
            "WHERE t.typname = 'profile_status' ORDER BY e.enumsortorder"
        )
        return has_table, [row["enumlabel"] for row in values]
    finally:
        await conn.close()


async def test_0004_down_removes_the_profile_table_and_its_type(empty_database: str) -> None:
    await migrate("upgrade", "head", database=empty_database)
    assert await profile_objects(empty_database) == (True, ["pending", "approved", "rejected"])

    await migrate("downgrade", "0003", database=empty_database)
    assert await profile_objects(empty_database) == (False, [])

    await migrate("upgrade", "head", database=empty_database)
    assert await profile_objects(empty_database) == (True, ["pending", "approved", "rejected"])


async def admin_action_objects(database: str) -> tuple[bool, bool, bool]:
    """Whether the table and the Admin list's index exist, and whether the app may update it."""
    conn = await connect_as_migrator(database)
    try:
        has_table = await conn.fetchval("SELECT to_regclass('admin_action') IS NOT NULL")
        has_index = await conn.fetchval(
            "SELECT to_regclass('organizer_profile_status_applied_at_id_idx') IS NOT NULL"
        )
        may_update = bool(
            has_table
            and await conn.fetchval(
                "SELECT has_table_privilege('concert_app', 'admin_action', 'UPDATE')"
            )
        )
        return has_table, has_index, may_update
    finally:
        await conn.close()


async def test_0005_and_0006_up_down_up(empty_database: str) -> None:
    await migrate("upgrade", "head", database=empty_database)
    assert await admin_action_objects(empty_database) == (True, True, False)

    await migrate("downgrade", "0004", database=empty_database)
    assert await admin_action_objects(empty_database) == (False, False, False)

    await migrate("upgrade", "head", database=empty_database)
    assert await admin_action_objects(empty_database) == (True, True, False)


async def admin_action_indexes(database: str) -> list[str]:
    conn = await connect_as_migrator(database)
    try:
        rows = await conn.fetch(
            "SELECT indexname FROM pg_indexes WHERE tablename = 'admin_action' "
            "AND indexname <> 'admin_action_pkey' ORDER BY indexname"
        )
    finally:
        await conn.close()
    return [row["indexname"] for row in rows]


async def test_0007_up_down_up_makes_and_drops_the_list_indexes(empty_database: str) -> None:
    expected = [
        "admin_action_action_created_at_id_idx",
        "admin_action_admin_id_created_at_id_idx",
        "admin_action_created_at_id_idx",
        "admin_action_target_type_target_id_created_at_id_idx",
    ]
    await migrate("upgrade", "head", database=empty_database)
    assert await admin_action_indexes(empty_database) == expected

    await migrate("downgrade", "0006", database=empty_database)
    assert await admin_action_indexes(empty_database) == []

    await migrate("upgrade", "head", database=empty_database)
    assert await admin_action_indexes(empty_database) == expected


async def show_objects(database: str) -> tuple[list[str], list[str], list[str], bool]:
    """The three Show tables, the labels of the two status types, the names of every constraint of
    the three tables, and whether the app user may write all three."""
    conn = await connect_as_migrator(database)
    try:
        tables = await conn.fetch(
            "SELECT tablename FROM pg_tables "
            "WHERE tablename IN ('show', 'show_block', 'show_seat') ORDER BY tablename"
        )
        labels = await conn.fetch(
            "SELECT t.typname || ':' || e.enumlabel AS label FROM pg_enum e "
            "JOIN pg_type t ON t.oid = e.enumtypid "
            "WHERE t.typname IN ('show_status', 'seat_status') "
            "ORDER BY t.typname, e.enumsortorder"
        )
        constraints = await conn.fetch(
            # PostgreSQL 18 lists every NOT NULL as a constraint too (type `n`): not the rules here.
            "SELECT conname FROM pg_constraint WHERE contype <> 'n' AND conrelid IN "
            "(SELECT oid FROM pg_class WHERE relname IN ('show', 'show_block', 'show_seat')) "
            "ORDER BY conname"
        )
        may_write = bool(tables) and all(
            [
                await conn.fetchval(
                    "SELECT has_table_privilege('concert_app', $1, $2)", table["tablename"], right
                )
                for table in tables
                for right in ("SELECT", "INSERT", "UPDATE", "DELETE")
            ]
        )
        return (
            [row["tablename"] for row in tables],
            [row["label"] for row in labels],
            [row["conname"] for row in constraints],
            may_write,
        )
    finally:
        await conn.close()


SHOW_CONSTRAINTS = [
    "show_block_pkey",
    "show_block_price_check",
    "show_block_row_count_check",
    "show_block_seats_per_row_check",
    "show_block_show_id_fkey",
    "show_block_show_id_position_key",
    "show_booking_window_check",
    "show_organizer_id_fkey",
    "show_pkey",
    "show_refund_deadline_check",
    "show_seat_pkey",
    "show_seat_seat_index_check",
    "show_seat_show_block_id_fkey",
    "show_seat_show_id_fkey",
    "show_seat_show_id_seat_index_key",
    "show_ticket_limit_check",
    "show_venue_id_fkey",
]
SHOW_LABELS = [
    "seat_status:available",
    "seat_status:booked",
    "show_status:published",
    "show_status:cancelled",
]


async def test_0008_up_down_up_makes_and_drops_the_show_tables_and_types(
    empty_database: str,
) -> None:
    present = (["show", "show_block", "show_seat"], SHOW_LABELS, SHOW_CONSTRAINTS, True)
    await migrate("upgrade", "head", database=empty_database)
    assert await show_objects(empty_database) == present

    await migrate("downgrade", "0007", database=empty_database)
    assert await show_objects(empty_database) == ([], [], [], False)

    await migrate("upgrade", "head", database=empty_database)
    assert await show_objects(empty_database) == present


async def show_indexes(database: str) -> list[str]:
    """The Organizer list's index: its name and its columns in order."""
    conn = await connect_as_migrator(database)
    try:
        rows = await conn.fetch(
            "SELECT indexname, indexdef FROM pg_indexes "
            "WHERE indexname = 'show_organizer_id_starts_at_id_idx'"
        )
    finally:
        await conn.close()
    return [f"{row['indexname']}: {row['indexdef'].split(' USING ')[1]}" for row in rows]


async def test_0009_up_down_up_makes_and_drops_the_organizer_index(empty_database: str) -> None:
    expected = ["show_organizer_id_starts_at_id_idx: btree (organizer_id, starts_at, id)"]
    await migrate("upgrade", "head", database=empty_database)
    assert await show_indexes(empty_database) == expected

    await migrate("downgrade", "0008", database=empty_database)
    assert await show_indexes(empty_database) == []

    await migrate("upgrade", "head", database=empty_database)
    assert await show_indexes(empty_database) == expected


async def booked_index(database: str) -> list[str]:
    """The partial index of booked Seats: its name and its condition, when it exists."""
    conn = await connect_as_migrator(database)
    try:
        rows = await conn.fetch(
            "SELECT indexname, indexdef FROM pg_indexes "
            "WHERE indexname = 'show_seat_show_id_seat_index_booked_idx'"
        )
    finally:
        await conn.close()
    return [f"{row['indexname']}: {row['indexdef'].split(' USING ')[1]}" for row in rows]


async def test_0010_up_down_up_makes_and_drops_the_partial_booked_index(
    empty_database: str,
) -> None:
    expected = [
        "show_seat_show_id_seat_index_booked_idx: "
        "btree (show_id, seat_index) WHERE (status = 'booked'::seat_status)"
    ]
    await migrate("upgrade", "head", database=empty_database)
    assert await booked_index(empty_database) == expected

    await migrate("downgrade", "0009", database=empty_database)
    assert await booked_index(empty_database) == []

    await migrate("upgrade", "head", database=empty_database)
    assert await booked_index(empty_database) == expected


SEARCH_INDEXES = [
    "show_description_fts_idx",
    "show_name_trgm_idx",
    "show_performer_trgm_idx",
    "show_starts_at_id_published_idx",
    "show_venue_id_idx",
]


async def search_objects(database: str) -> tuple[list[str], list[str], list[str]]:
    """The two extensions, the wrapper (volatility and parallel safety) and the search indexes."""
    conn = await connect_as_migrator(database)
    try:
        extensions = await conn.fetch(
            "SELECT extname FROM pg_extension WHERE extname IN ('pg_trgm', 'unaccent') "
            "ORDER BY extname"
        )
        wrapper = await conn.fetch(
            "SELECT provolatile::text || proparallel::text AS kind FROM pg_proc "
            "WHERE proname = 'immutable_unaccent'"
        )
        indexes = await conn.fetch(
            "SELECT indexname FROM pg_indexes WHERE tablename = 'show' AND indexname = ANY($1) "
            "ORDER BY indexname",
            SEARCH_INDEXES,
        )
    finally:
        await conn.close()
    return (
        [row["extname"] for row in extensions],
        [row["kind"] for row in wrapper],
        [row["indexname"] for row in indexes],
    )


async def test_0011_up_down_up_makes_and_drops_the_extensions_the_wrapper_and_the_indexes(
    empty_database: str,
) -> None:
    # `is`: immutable and parallel safe; a plain function would be `vu` (volatile, unsafe).
    present = (["pg_trgm", "unaccent"], ["is"], SEARCH_INDEXES)
    await migrate("upgrade", "head", database=empty_database)
    assert await search_objects(empty_database) == present

    await migrate("downgrade", "0010", database=empty_database)
    assert await search_objects(empty_database) == ([], [], [])

    await migrate("upgrade", "head", database=empty_database)
    assert await search_objects(empty_database) == present


async def test_0011_the_app_user_may_call_the_wrapper_and_it_survives_an_empty_search_path(
    empty_database: str,
) -> None:
    await migrate("upgrade", "head", database=empty_database)
    conn = await connect_as("concert_app", SERVICES.app_password, empty_database)
    try:
        spelt = await conn.fetchval(
            "SELECT public.immutable_unaccent('Beyonc\u00e9 \u00d1and\u00fa')"
        )
        assert spelt == "Beyonce Nandu"
        # What a restore and the maintenance commands run with: a `search_path` that names nothing.
        # The wrapper names its schema and its dictionary, so it still resolves.
        await conn.execute("SET search_path = ''")
        assert await conn.fetchval("SELECT public.immutable_unaccent('\u00e9')") == "e"
    finally:
        await conn.close()


async def webhook_event_objects(
    database: str, table: str = "clerk_webhook_event"
) -> tuple[list[str], bool, list[str], list[str]]:
    """The table's columns, its trigger, the app user's privileges and the primary key's columns."""
    conn = await connect_as_migrator(database)
    try:
        columns = await conn.fetch(
            "SELECT column_name || ' ' || data_type || ' ' || is_nullable AS spec "
            "FROM information_schema.columns WHERE table_name = $1 ORDER BY column_name",
            table,
        )
        trigger = await conn.fetchval(
            "SELECT EXISTS (SELECT 1 FROM pg_trigger WHERE tgname = $1 AND NOT tgisinternal)",
            f"{table}_set_updated_at",
        )
        privileges = (
            [
                kind
                for kind in ("SELECT", "INSERT", "UPDATE", "DELETE")
                if await conn.fetchval(
                    "SELECT has_table_privilege('concert_app', $1, $2)", table, kind
                )
            ]
            if columns
            else []
        )
        key = await conn.fetch(
            "SELECT a.attname FROM pg_index i JOIN pg_attribute a ON a.attrelid = i.indrelid "
            "AND a.attnum = ANY (i.indkey) WHERE i.indrelid = to_regclass($1) AND i.indisprimary",
            table,
        )
    finally:
        await conn.close()
    return [row["spec"] for row in columns], trigger, privileges, [row["attname"] for row in key]


async def test_0012_up_down_up_makes_and_drops_the_webhook_event_table(
    empty_database: str,
) -> None:
    present = (
        [
            "created_at timestamp with time zone NO",
            "event_id text NO",
            "event_type text NO",
            "updated_at timestamp with time zone NO",
        ],
        True,
        # Not restricted like `admin_action`: the cleanup of old rows will need DELETE.
        ["SELECT", "INSERT", "UPDATE", "DELETE"],
        ["event_id"],
    )
    await migrate("upgrade", "head", database=empty_database)
    assert await webhook_event_objects(empty_database) == present

    await migrate("downgrade", "0011", database=empty_database)
    assert await webhook_event_objects(empty_database) == ([], False, [], [])

    await migrate("upgrade", "head", database=empty_database)
    assert await webhook_event_objects(empty_database) == present


async def payment_objects(database: str) -> tuple[list[str], list[str], list[str], list[str]]:
    """The status labels, the two tables' constraints, their extra indexes and the app user's
    privileges on `payment`."""
    conn = await connect_as_migrator(database)
    try:
        has_type = await conn.fetchval("SELECT to_regtype('payment_status') IS NOT NULL")
        labels = (
            [
                row["label"]
                for row in await conn.fetch(
                    "SELECT enumlabel AS label FROM pg_enum WHERE enumtypid = "
                    "'payment_status'::regtype ORDER BY enumsortorder"
                )
            ]
            if has_type
            else []
        )
        constraints = await conn.fetch(
            "SELECT conname FROM pg_constraint WHERE conrelid IN "
            "(to_regclass('payment'), to_regclass('payment_seat')) "
            # PostgreSQL 18 lists each NOT NULL as a constraint of type n.
            "AND contype <> 'n' ORDER BY conname"
        )
        indexes = await conn.fetch(
            "SELECT indexname FROM pg_indexes WHERE tablename IN ('payment', 'payment_seat') "
            "AND indexname LIKE '%\\_idx' ORDER BY indexname"
        )
        privileges = (
            [
                kind
                for kind in ("SELECT", "INSERT", "UPDATE", "DELETE")
                if await conn.fetchval(
                    "SELECT has_table_privilege('concert_app', 'payment', $1)", kind
                )
            ]
            if constraints
            else []
        )
    finally:
        await conn.close()
    return (
        labels,
        [row["conname"] for row in constraints],
        [row["indexname"] for row in indexes],
        privileges,
    )


async def test_0013_up_down_up_makes_and_drops_the_payment_tables(empty_database: str) -> None:
    present = (
        ["created", "paid", "failed", "refund_pending", "refunded"],
        [
            "payment_account_id_fkey",
            "payment_amount_check",
            "payment_gateway_order_id_key",
            "payment_pkey",
            "payment_reservation_id_key",
            "payment_seat_amounts_check",
            "payment_seat_payment_id_fkey",
            "payment_seat_payment_id_show_seat_id_key",
            "payment_seat_pkey",
            "payment_seat_show_seat_id_fkey",
            "payment_show_id_fkey",
        ],
        ["payment_account_id_idx", "payment_seat_show_seat_id_idx"],
        ["SELECT", "INSERT", "UPDATE", "DELETE"],
    )
    # To 0013 itself: 0014 adds two constraints to `payment` (its own test).
    await migrate("upgrade", "0013", database=empty_database)
    assert await payment_objects(empty_database) == present

    await migrate("downgrade", "0012", database=empty_database)
    assert await payment_objects(empty_database) == ([], [], [], [])

    await migrate("upgrade", "0013", database=empty_database)
    assert await payment_objects(empty_database) == present


async def test_0015_up_down_up_makes_and_drops_the_razorpay_event_table(
    empty_database: str,
) -> None:
    # Razorpay's events have their own table, like Clerk's (0012): one area owns each table.
    present = (
        [
            "created_at timestamp with time zone NO",
            "event_id text NO",
            "event_type text NO",
            "updated_at timestamp with time zone NO",
        ],
        True,
        ["SELECT", "INSERT", "UPDATE", "DELETE"],
        ["event_id"],
    )
    await migrate("upgrade", "head", database=empty_database)
    assert await webhook_event_objects(empty_database, "razorpay_webhook_event") == present

    await migrate("downgrade", "0014", database=empty_database)
    assert await webhook_event_objects(empty_database, "razorpay_webhook_event") == (
        [],
        False,
        [],
        [],
    )
    # Clerk's table is not touched by this one's way down.
    assert (await webhook_event_objects(empty_database))[3] == ["event_id"]

    await migrate("upgrade", "head", database=empty_database)
    assert await webhook_event_objects(empty_database, "razorpay_webhook_event") == present


async def reconcile_objects(database: str) -> tuple[list[str], list[str]]:
    """The reconciliation marker column of `payment` and the finder's partial index (09-06)."""
    conn = await connect_as_migrator(database)
    try:
        columns = await conn.fetch(
            "SELECT column_name || ' ' || data_type || ' ' || is_nullable AS col "
            "FROM information_schema.columns WHERE table_name = 'payment' "
            "AND column_name = 'reconciled_at'"
        )
        indexes = await conn.fetch(
            "SELECT indexname, indexdef FROM pg_indexes WHERE indexname = 'payment_reconcile_idx'"
        )
    finally:
        await conn.close()
    return (
        [row["col"] for row in columns],
        [f"{row['indexname']}: {row['indexdef'].split(' USING ')[1]}" for row in indexes],
    )


async def test_0016_up_down_up_makes_and_drops_the_reconcile_marker_and_index(
    empty_database: str,
) -> None:
    # The finder reads only the rows in the middle of a payment, oldest marker first (3.14 job 2).
    present = (
        ["reconciled_at timestamp with time zone YES"],
        [
            "payment_reconcile_idx: btree (reconciled_at NULLS FIRST, created_at, id) "
            "WHERE ((status = 'created'::payment_status) OR "
            "((status = 'paid'::payment_status) AND (captured_at IS NULL)))"
        ],
    )
    await migrate("upgrade", "head", database=empty_database)
    assert await reconcile_objects(empty_database) == present

    await migrate("downgrade", "0015", database=empty_database)
    assert await reconcile_objects(empty_database) == ([], [])

    await migrate("upgrade", "head", database=empty_database)
    assert await reconcile_objects(empty_database) == present


async def email_objects(database: str) -> tuple[list[str], list[str], list[str], list[str]]:
    """The two types' labels, the `email` table's constraints, indexes and triggers."""
    conn = await connect_as_migrator(database)
    try:
        labels = await conn.fetch(
            "SELECT t.typname || ': ' || string_agg(e.enumlabel, ', ' ORDER BY e.enumsortorder) "
            "AS line FROM pg_enum e JOIN pg_type t ON t.oid = e.enumtypid "
            "WHERE t.typname IN ('email_kind', 'email_status') GROUP BY t.typname ORDER BY 1"
        )
        constraints = await conn.fetch(
            "SELECT conname FROM pg_constraint WHERE conrelid = to_regclass('email') "
            "AND contype <> 'n' ORDER BY conname"
        )
        indexes = await conn.fetch(
            "SELECT indexname, indexdef FROM pg_indexes WHERE tablename = 'email' "
            "AND indexname LIKE '%\\_idx' ORDER BY indexname"
        )
        triggers = await conn.fetch(
            "SELECT tgname FROM pg_trigger WHERE tgrelid = to_regclass('email') "
            "AND NOT tgisinternal ORDER BY tgname"
        )
    finally:
        await conn.close()
    return (
        [row["line"] for row in labels],
        [row["conname"] for row in constraints],
        [f"{row['indexname']}: {row['indexdef'].split(' USING ')[1]}" for row in indexes],
        [row["tgname"] for row in triggers],
    )


async def test_0017_up_down_up_makes_and_drops_the_email_outbox(empty_database: str) -> None:
    # Up to 0017 only: 0021 adds two kinds, a column, a key and an index (its own test).
    present = (
        [
            "email_kind: ticket, organizer_decision, reminder",
            "email_status: ready, sending, sent, failed, cancelled",
        ],
        [
            "email_account_id_fkey",
            "email_booking_id_fkey",
            "email_dedupe_key_key",
            "email_failure_reason_check",
            "email_organizer_profile_id_fkey",
            "email_pkey",
            "email_priority_check",
            "email_sent_at_check",
            "email_subject_check",
            "email_tries_check",
        ],
        [
            "email_account_id_idx: btree (account_id)",
            "email_booking_id_idx: btree (booking_id) WHERE (booking_id IS NOT NULL)",
            "email_organizer_profile_id_idx: btree (organizer_profile_id) "
            "WHERE (organizer_profile_id IS NOT NULL)",
            "email_priority_next_attempt_at_idx: btree (priority, next_attempt_at) WHERE "
            "(status = ANY (ARRAY['ready'::email_status, 'sending'::email_status, "
            "'failed'::email_status]))",
            "email_sent_at_idx: btree (sent_at) WHERE (status = 'sent'::email_status)",
        ],
        ["email_set_updated_at"],
    )
    await migrate("upgrade", "0017", database=empty_database)
    assert await email_objects(empty_database) == present

    await migrate("downgrade", "0016", database=empty_database)
    assert await email_objects(empty_database) == ([], [], [], [])

    await migrate("upgrade", "0017", database=empty_database)
    assert await email_objects(empty_database) == present


@pytest.mark.parametrize(
    ("kind", "subject", "status", "sent_at", "reason", "refused_by"),
    [
        # A ticket names its Booking, a decision its profile, and only that.
        ("ticket", None, "ready", False, None, "email_subject_check"),
        ("organizer_decision", None, "ready", False, None, "email_subject_check"),
        ("ticket", "organizer_profile_id", "ready", False, None, "email_subject_check"),
        ("organizer_decision", "booking_id", "ready", False, None, "email_subject_check"),
        # `sent` and its time come together.
        ("ticket", "booking_id", "sent", False, None, "email_sent_at_check"),
        ("ticket", "booking_id", "ready", True, None, "email_sent_at_check"),
        # A reason only on `failed` and `cancelled`, and always there.
        ("ticket", "booking_id", "failed", False, None, "email_failure_reason_check"),
        ("ticket", "booking_id", "cancelled", False, None, "email_failure_reason_check"),
        ("ticket", "booking_id", "ready", False, "unavailable", "email_failure_reason_check"),
    ],
)
async def test_0017_refuses_a_row_that_breaks_a_rule(
    empty_database: str,
    kind: str,
    subject: str | None,
    status: str,
    sent_at: bool,
    reason: str | None,
    refused_by: str,
) -> None:
    await migrate("upgrade", "head", database=empty_database)
    conn = await connect_as_migrator(empty_database)
    try:
        # The checks run before the foreign keys (Postgres checks a row, then runs the key
        # triggers), so made-up IDs reach the rule under test.
        with pytest.raises(asyncpg.CheckViolationError) as refused:
            await conn.execute(
                "INSERT INTO email (kind, account_id, booking_id, organizer_profile_id, "
                "dedupe_key, priority, status, sent_at, failure_reason) VALUES ($1::email_kind, "
                "gen_random_uuid(), CASE WHEN $2 = 'booking_id' THEN gen_random_uuid() END, "
                "CASE WHEN $2 = 'organizer_profile_id' THEN gen_random_uuid() END, 'k', 1, "
                "$3::email_status, CASE WHEN $4 THEN now() END, $5)",
                kind,
                subject or "",
                status,
                sent_at,
                reason,
            )
    finally:
        await conn.close()
    assert refused.value.constraint_name == refused_by


async def booking_objects(database: str) -> tuple[list[str], list[str], list[str], list[str]]:
    """The `booking_status` labels, the constraints of `booking` and `ticket` and the ones 0014
    adds to `payment`, their `_idx` indexes, and the new `payment` columns."""
    conn = await connect_as_migrator(database)
    try:
        labels = [
            row["label"]
            for row in await conn.fetch(
                "SELECT e.enumlabel AS label FROM pg_enum e JOIN pg_type t ON t.oid = e.enumtypid "
                "WHERE t.typname = 'booking_status' ORDER BY e.enumsortorder"
            )
        ]
        constraints = await conn.fetch(
            "SELECT conname FROM pg_constraint WHERE (conrelid IN "
            "(to_regclass('booking'), to_regclass('ticket')) "
            "OR conname IN ('payment_gateway_payment_id_key', 'payment_failure_reason_check')) "
            "AND contype <> 'n' ORDER BY conname"
        )
        indexes = await conn.fetch(
            "SELECT indexname FROM pg_indexes WHERE tablename IN ('booking', 'ticket') "
            "AND indexname LIKE '%\\_idx' ORDER BY indexname"
        )
        columns = await conn.fetch(
            "SELECT column_name FROM information_schema.columns WHERE table_name = 'payment' "
            "AND column_name IN ('gateway_payment_id', 'captured_at', 'failure_reason') "
            "ORDER BY column_name"
        )
    finally:
        await conn.close()
    return (
        labels,
        [row["conname"] for row in constraints],
        [row["indexname"] for row in indexes],
        [row["column_name"] for row in columns],
    )


async def test_0014_up_down_up_makes_and_drops_the_booking_tables(empty_database: str) -> None:
    present = (
        ["confirmed", "refunded", "cancelled"],
        [
            "booking_account_id_fkey",
            "booking_code_check",
            "booking_code_key",
            "booking_payment_id_fkey",
            "booking_payment_id_key",
            "booking_pkey",
            "payment_failure_reason_check",
            "payment_gateway_payment_id_key",
            "ticket_booking_id_fkey",
            "ticket_pkey",
            "ticket_show_seat_id_fkey",
            "ticket_show_seat_id_key",
        ],
        ["booking_account_id_idx", "ticket_booking_id_idx"],
        ["captured_at", "failure_reason", "gateway_payment_id"],
    )
    await migrate("upgrade", "head", database=empty_database)
    assert await booking_objects(empty_database) == present

    await migrate("downgrade", "0013", database=empty_database)
    assert await booking_objects(empty_database) == ([], [], [], [])

    await migrate("upgrade", "head", database=empty_database)
    assert await booking_objects(empty_database) == present


async def test_each_run_logs_the_versions(empty_database: str) -> None:
    with capture_logs() as logs:
        await migrate("upgrade", "head", database=empty_database)
        await migrate("upgrade", "head", database=empty_database)
        await migrate("downgrade", "base", database=empty_database)

    assert logs == [
        {"event": "migrated", "from_version": None, "to_version": "0026", "log_level": "info"},
        {"event": "migrations_up_to_date", "version": "0026", "log_level": "info"},
        {"event": "migrated", "from_version": "0026", "to_version": None, "log_level": "info"},
    ]


def alembic_command(env: dict[str, str]) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "-m", "alembic", "upgrade", "head"],
        cwd=BACKEND,
        env={k: v for k, v in os.environ.items() if not k.startswith("CONCERT_")} | env,
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )


def command_env(database: str) -> dict[str, str]:
    return settings_env(database_name=database, log_format="json") | {
        "CONCERT_MIGRATION_DATABASE_USER": MIGRATOR,
        "CONCERT_MIGRATION_DATABASE_PASSWORD": SERVICES.migrator_password.get_secret_value(),
    }


def test_the_alembic_command_reads_its_settings_from_the_environment(empty_database: str) -> None:
    result = alembic_command(command_env(empty_database))

    assert result.returncode == 0, result.stderr
    lines = [json.loads(line) for line in result.stdout.splitlines()]
    [migrated] = [line for line in lines if line["event"] == "migrated"]
    assert migrated["from_version"] is None
    assert migrated["to_version"] == "0026"
    assert migrated["service"] == "migrate"


def test_the_alembic_command_stops_on_a_missing_setting(empty_database: str) -> None:
    env = command_env(empty_database)
    del env["CONCERT_MIGRATION_DATABASE_PASSWORD"]

    result = alembic_command(env)

    assert result.returncode == 1
    assert "Setting CONCERT_MIGRATION_DATABASE_PASSWORD: Field required" in result.stderr


def test_the_alembic_command_runs_the_production_check(empty_database: str) -> None:
    env = command_env(empty_database) | {
        "CONCERT_CORE_ENVIRONMENT": "production",
        "CONCERT_CORE_USE_SENTRY": "true",
        "CONCERT_CORE_SENTRY_DSN": "https://0123456789abcdef0123456789abcdef@o1.ingest.example.invalid/42",
        "CONCERT_CORE_DATABASE_PASSWORD": "k" * 32,
        "CONCERT_CORE_DATABASE_SSL_MODE": "verify-full",
        "CONCERT_CORE_DATABASE_SSL_ROOT_CERT": str(TEST_CA),
        "CONCERT_MIGRATION_DATABASE_PASSWORD": "changethis-" + "k" * 30,
    }

    result = alembic_command(env)

    assert result.returncode == 1
    assert "CONCERT_MIGRATION_DATABASE_PASSWORD: the secret is a placeholder" in result.stderr


@pytest.fixture
async def migrator_table() -> AsyncIterator[None]:
    """A table the migration user makes after the first migration, as every later one."""
    migrator = await connect_as_migrator()
    try:
        await migrator.execute(
            """
            CREATE TABLE privilege_probe (
                id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
                name text NOT NULL,
                created_at timestamptz NOT NULL DEFAULT now(),
                updated_at timestamptz NOT NULL DEFAULT now()
            )
            """
        )
        await migrator.execute(
            "CREATE TRIGGER privilege_probe_set_updated_at BEFORE UPDATE ON privilege_probe "
            "FOR EACH ROW EXECUTE FUNCTION set_updated_at()"
        )
        yield
        await migrator.execute("DROP TABLE privilege_probe")
    finally:
        await migrator.close()


@pytest.mark.usefixtures("migrator_table")
async def test_the_app_user_reads_and_writes_rows() -> None:
    app = await connect_as("concert_app", SERVICES.app_password)
    try:
        await app.execute("INSERT INTO privilege_probe (name) VALUES ('a')")
        await app.execute("UPDATE privilege_probe SET name = 'b'")
        assert await app.fetchval("SELECT name FROM privilege_probe") == "b"
        await app.execute("DELETE FROM privilege_probe")
        assert await app.fetchval("SELECT count(*) FROM privilege_probe") == 0
    finally:
        await app.close()


@pytest.mark.usefixtures("migrator_table")
@pytest.mark.parametrize(
    "statement",
    [
        "CREATE TABLE app_made (id int)",
        "ALTER TABLE privilege_probe ADD COLUMN extra int",
        "DROP TABLE privilege_probe",
        "TRUNCATE privilege_probe",
    ],
)
async def test_the_app_user_cannot_change_the_schema(statement: str) -> None:
    app = await connect_as("concert_app", SERVICES.app_password)
    try:
        with pytest.raises(asyncpg.InsufficientPrivilegeError):
            await app.execute(statement)
    finally:
        await app.close()


@pytest.mark.usefixtures("migrator_table")
async def test_the_read_only_user_reads_but_never_writes() -> None:
    readonly = await connect_as("concert_readonly", SERVICES.readonly_password)
    try:
        assert await readonly.fetchval("SELECT count(*) FROM privilege_probe") == 0
        with pytest.raises(asyncpg.InsufficientPrivilegeError):
            await readonly.execute("INSERT INTO privilege_probe (name) VALUES ('a')")
        with pytest.raises(asyncpg.InsufficientPrivilegeError):
            await readonly.execute("CREATE TABLE readonly_made (id int)")
    finally:
        await readonly.close()


@pytest.mark.usefixtures("migrator_table")
async def test_the_trigger_sets_updated_at_and_keeps_created_at() -> None:
    past = datetime(2000, 1, 1, tzinfo=UTC)
    migrator = await connect_as_migrator()
    try:
        row_id = await migrator.fetchval(
            "INSERT INTO privilege_probe (name, created_at, updated_at) "
            "VALUES ('a', $1, $1) RETURNING id",
            past,
        )
        await migrator.execute("UPDATE privilege_probe SET name = 'b' WHERE id = $1", row_id)
        row = await migrator.fetchrow(
            "SELECT created_at, updated_at, now() AS now FROM privilege_probe WHERE id = $1",
            row_id,
        )
    finally:
        await migrator.close()

    assert row is not None
    assert row["created_at"] == past
    # Postgres's now(), not Python's clock (testing.md): the update ran in an earlier transaction.
    assert past < row["updated_at"] <= row["now"]


async def payment_show_index(database: str) -> list[str]:
    """The index of a Show's payments: its name and columns, when it exists."""
    conn = await connect_as_migrator(database)
    try:
        rows = await conn.fetch(
            "SELECT indexname, indexdef FROM pg_indexes WHERE indexname = 'payment_show_id_idx'"
        )
    finally:
        await conn.close()
    return [f"{row['indexname']}: {row['indexdef'].split(' USING ')[1]}" for row in rows]


async def test_0019_up_down_up_makes_and_drops_the_index_of_a_shows_payments(
    empty_database: str,
) -> None:
    # The Organizer's sales and Buyer list read one Show's payments (11-04, 11-05).
    expected = ["payment_show_id_idx: btree (show_id)"]
    await migrate("upgrade", "head", database=empty_database)
    assert await payment_show_index(empty_database) == expected

    await migrate("downgrade", "0018", database=empty_database)
    assert await payment_show_index(empty_database) == []

    await migrate("upgrade", "head", database=empty_database)
    assert await payment_show_index(empty_database) == expected


async def payment_refund_columns(database: str) -> list[str]:
    """The refund columns of `payment` and its refund reason check, by name."""
    conn = await connect_as_migrator(database)
    try:
        columns = await conn.fetch(
            "SELECT column_name || ' ' || data_type || coalesce(' ' || column_default, '') AS c "
            "FROM information_schema.columns WHERE table_name = 'payment' "
            "AND (column_name LIKE '%refund%') ORDER BY column_name"
        )
        checks = await conn.fetch(
            "SELECT conname FROM pg_constraint WHERE conname = 'payment_refund_reason_check'"
        )
    finally:
        await conn.close()
    return [row["c"] for row in columns] + [row["conname"] for row in checks]


async def test_0020_up_down_up_adds_and_drops_the_refund_columns(empty_database: str) -> None:
    # What the refund task writes (13-02; 3.7 step 2, 3.14 job 3).
    expected = [
        "gateway_refund_id text",
        "next_refund_at timestamp with time zone",
        "refund_amount numeric",
        "refund_reason text",
        "refund_refusals smallint 0",
        "refund_requested_at timestamp with time zone",
        "payment_refund_reason_check",
    ]
    await migrate("upgrade", "0020", database=empty_database)
    assert await payment_refund_columns(empty_database) == expected

    await migrate("downgrade", "0019", database=empty_database)
    assert await payment_refund_columns(empty_database) == []

    await migrate("upgrade", "0020", database=empty_database)
    assert await payment_refund_columns(empty_database) == expected


async def test_0021_up_down_up_adds_and_drops_the_refund_emails(empty_database: str) -> None:
    # The two refund emails and the payment a `money_returning` email names (13-03).
    await migrate("upgrade", "0021", database=empty_database)
    labels, constraints, indexes, _ = await email_objects(empty_database)
    assert labels[0] == (
        "email_kind: ticket, organizer_decision, reminder, refund, money_returning"
    )
    assert "email_payment_id_fkey" in constraints
    assert "email_payment_id_idx: btree (payment_id) WHERE (payment_id IS NOT NULL)" in indexes
    conn = await connect_as_migrator(empty_database)
    try:
        refunded_at = await conn.fetchval(
            "SELECT count(*) FROM information_schema.columns "
            "WHERE table_name = 'payment' AND column_name = 'refunded_at'"
        )
    finally:
        await conn.close()
    assert refunded_at == 1

    await migrate("downgrade", "0020", database=empty_database)
    labels, constraints, indexes, _ = await email_objects(empty_database)
    assert labels[0] == "email_kind: ticket, organizer_decision, reminder"
    assert "email_payment_id_fkey" not in constraints
    assert [i for i in indexes if i.startswith("email_payment_id_idx")] == []

    await migrate("upgrade", "0021", database=empty_database)
    labels, _, _, _ = await email_objects(empty_database)
    assert labels[0] == (
        "email_kind: ticket, organizer_decision, reminder, refund, money_returning"
    )


async def test_0022_up_down_up_adds_and_drops_the_refused_refund_columns(
    empty_database: str,
) -> None:
    # Job 4's marker, the Admin's list and the "refund delayed" email (13-04).
    columns = ["gateway_refund_at", "refund_queued_at", "refund_sent_to_admin_at"]

    async def present() -> list[str]:
        conn = await connect_as_migrator(empty_database)
        try:
            rows = await conn.fetch(
                "SELECT column_name FROM information_schema.columns WHERE table_name = 'payment' "
                "AND column_name = ANY($1::text[]) ORDER BY column_name",
                columns,
            )
        finally:
            await conn.close()
        return [row["column_name"] for row in rows]

    with_delayed = (
        "email_kind: ticket, organizer_decision, reminder, refund, money_returning, refund_delayed"
    )
    await migrate("upgrade", "0022", database=empty_database)
    labels, constraints, _, _ = await email_objects(empty_database)
    assert (labels[0], await present()) == (with_delayed, columns)
    assert "email_subject_check" in constraints

    await migrate("downgrade", "0021", database=empty_database)
    labels, constraints, _, _ = await email_objects(empty_database)
    assert labels[0] == (
        "email_kind: ticket, organizer_decision, reminder, refund, money_returning"
    )
    assert "email_subject_check" in constraints
    assert await present() == []

    await migrate("upgrade", "0022", database=empty_database)
    labels, _, _, _ = await email_objects(empty_database)
    assert (labels[0], await present()) == (with_delayed, columns)


async def test_0023_up_down_up_adds_and_drops_the_refund_check_marker(empty_database: str) -> None:
    async def present() -> int:
        conn = await connect_as_migrator(empty_database)
        try:
            found: int = await conn.fetchval(
                "SELECT count(*) FROM information_schema.columns "
                "WHERE table_name = 'payment' AND column_name = 'refund_checked_at'"
            )
        finally:
            await conn.close()
        return found

    await migrate("upgrade", "head", database=empty_database)
    assert await present() == 1
    await migrate("downgrade", "0022", database=empty_database)
    assert await present() == 0
    await migrate("upgrade", "head", database=empty_database)
    assert await present() == 1


async def test_0024_up_down_up_adds_and_drops_the_date_change_email(empty_database: str) -> None:
    before = (
        "email_kind: ticket, organizer_decision, reminder, refund, money_returning, refund_delayed"
    )
    await migrate("upgrade", "0024", database=empty_database)
    labels, constraints, _, _ = await email_objects(empty_database)
    assert labels[0] == f"{before}, schedule_change"
    await migrate("downgrade", "0023", database=empty_database)
    labels, constraints, _, _ = await email_objects(empty_database)
    assert (labels[0], "email_subject_check" in constraints) == (before, True)
    await migrate("upgrade", "0024", database=empty_database)
    labels, _, _, _ = await email_objects(empty_database)
    assert labels[0] == f"{before}, schedule_change"


async def test_0025_up_down_up_adds_and_drops_the_top_up_columns_check_and_email(
    empty_database: str,
) -> None:
    # The cancelled Show's top-up (13-14): the first refund's ID and amount, the total check and
    # the top-up email.
    before = (
        "email_kind: ticket, organizer_decision, reminder, refund, money_returning, "
        "refund_delayed, schedule_change"
    )

    async def present() -> tuple[list[str], int]:
        conn = await connect_as_migrator(empty_database)
        try:
            rows = await conn.fetch(
                "SELECT column_name FROM information_schema.columns WHERE table_name = 'payment' "
                "AND column_name LIKE 'first_refund%' ORDER BY column_name"
            )
            checks: int = await conn.fetchval(
                "SELECT count(*) FROM pg_constraint WHERE conname = 'payment_refund_total_check' "
                "AND convalidated"
            )
        finally:
            await conn.close()
        return [row["column_name"] for row in rows], checks

    added = (["first_refund_amount", "first_refund_id"], 1)
    await migrate("upgrade", "0025", database=empty_database)
    labels, _, _, _ = await email_objects(empty_database)
    assert (labels[0], await present()) == (f"{before}, refund_top_up", added)
    await migrate("downgrade", "0024", database=empty_database)
    labels, constraints, _, _ = await email_objects(empty_database)
    assert (labels[0], "email_subject_check" in constraints) == (before, True)
    assert await present() == ([], 0)
    await migrate("upgrade", "0025", database=empty_database)
    labels, _, _, _ = await email_objects(empty_database)
    assert (labels[0], await present()) == (f"{before}, refund_top_up", added)


async def admin_list_indexes(database: str) -> list[str]:
    """The indexes of the Admin's account and Show lists (13-13): name and what they index."""
    conn = await connect_as_migrator(database)
    try:
        rows = await conn.fetch(
            "SELECT indexname, indexdef FROM pg_indexes WHERE indexname IN ("
            "'account_created_at_id_idx', 'account_role_created_at_id_idx', "
            "'account_status_created_at_id_idx', 'account_email_trgm_idx', "
            "'show_starts_at_id_idx') ORDER BY indexname"
        )
    finally:
        await conn.close()
    return [f"{row['indexname']}: {row['indexdef'].split(' USING ')[1]}" for row in rows]


async def test_0026_up_down_up_makes_and_drops_the_admin_lists_indexes(
    empty_database: str,
) -> None:
    expected = [
        "account_created_at_id_idx: btree (created_at, id)",
        "account_email_trgm_idx: gin (email gin_trgm_ops)",
        "account_role_created_at_id_idx: btree (role, created_at, id)",
        "account_status_created_at_id_idx: btree (status, created_at, id)",
        "show_starts_at_id_idx: btree (starts_at, id)",
    ]
    await migrate("upgrade", "head", database=empty_database)
    assert await admin_list_indexes(empty_database) == expected
    await migrate("downgrade", "0025", database=empty_database)
    assert await admin_list_indexes(empty_database) == []
    await migrate("upgrade", "head", database=empty_database)
    assert await admin_list_indexes(empty_database) == expected
