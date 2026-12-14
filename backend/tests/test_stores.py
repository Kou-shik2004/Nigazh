"""The three store clients: each reaches its own server and database number (ticket 01-05)."""

import time
from collections.abc import Mapping

import pytest
from asgi_lifespan import LifespanManager
from redis.asyncio import Redis
from redis.exceptions import AuthenticationError, TimeoutError
from structlog.testing import capture_logs

from src import main
from src.core import config, health, power, stores
from tests.support import (
    PRODUCTION_READY,
    SCRIPT_CACHE_GROUP,
    SERVICES,
    WORKER,
    empty_stores,
    make_settings,
    running,
    serving,
    store_client,
)

KEPT = f"redis://{SERVICES.store_host}:{SERVICES.store_port}"
CACHE = f"redis://{SERVICES.cache_host}:{SERVICES.cache_port}"


async def test_each_client_reaches_its_own_server_and_database_number() -> None:
    # Three different numbers, so a swapped URL writes to the wrong one (29 to 31 are kept for this
    # test, above every worker's own number).
    settings = make_settings(
        store_url=f"{KEPT}/29", broker_url=f"{KEPT}/30", cache_url=f"{CACHE}/31"
    )
    key = f"probe:{WORKER}"
    async with running(settings) as (app, _):
        await app.state.store.set(key, "store")
        await app.state.broker.set(key, "broker")
        await app.state.cache.set(key, "cache")

    for server, db, value in [
        ("kept", 29, b"store"),
        ("kept", 30, b"broker"),
        ("cache", 31, b"cache"),
    ]:
        client = store_client(server, db)  # type: ignore[arg-type]
        try:
            assert await client.getdel(key) == value, (server, db)
        finally:
            await client.aclose()


async def test_the_start_up_lines_read_back_each_client() -> None:
    settings = make_settings(
        store_url=f"{KEPT}/29",
        broker_url=f"{KEPT}/30",
        cache_url=f"{CACHE}/31",
        store_connect_timeout_seconds=0.7,
        store_command_timeout_seconds=0.9,
    )
    app = main.create_app(settings)
    with capture_logs() as logs:
        async with LifespanManager(app):
            pass

    ready = [line for line in logs if line["event"] == "store_ready"]
    common = {"event": "store_ready", "log_level": "info", "connect_timeout_seconds": 0.7}
    assert ready == [
        common
        | {
            "store": "kept",
            "host": SERVICES.store_host,
            "port": SERVICES.store_port,
            "db": 29,
            "command_timeout_seconds": 0.9,
        },
        common
        | {
            "store": "broker",
            "host": SERVICES.store_host,
            "port": SERVICES.store_port,
            "db": 30,
            "command_timeout_seconds": 0.9,
        },
        common
        | {
            "store": "cache",
            "host": SERVICES.cache_host,
            "port": SERVICES.cache_port,
            "db": 31,
            "command_timeout_seconds": 0.9,
        },
    ]
    assert [line for line in logs if line["event"] == "dependency_unreachable"] == []


@pytest.mark.parametrize(
    ("setting", "refused"),
    [
        # The broker is on the kept store's server and uses its password.
        ("store_password", ["kept", "broker"]),
        ("cache_password", ["cache"]),
    ],
)
async def test_each_password_reaches_its_clients(setting: str, refused: list[str]) -> None:
    settings = make_settings(**{setting: "not-the-password"})
    app = main.create_app(settings)
    with capture_logs() as logs:
        async with LifespanManager(app):
            client = app.state.store if setting == "store_password" else app.state.cache
            with pytest.raises(AuthenticationError):
                await client.get("x")

    unreachable = [line for line in logs if line["event"] == "dependency_unreachable"]
    assert sorted(line["dependency"] for line in unreachable) == sorted(refused)
    # The store answered, with a refusal of the password: an error, not a refused connection.
    assert {line["error"] for line in unreachable} == {"error"}


async def test_a_dead_store_at_start_is_one_error_and_the_app_still_serves(
    closed_port: int,
) -> None:
    settings = make_settings(store_url=f"redis://127.0.0.1:{closed_port}/0")
    app = main.create_app(settings)
    with capture_logs() as logs:
        async with serving(app) as client:
            assert (await client.get("/no-such-path")).status_code == 404

    unreachable = [line for line in logs if line["event"] == "dependency_unreachable"]
    assert unreachable == [
        {
            "event": "dependency_unreachable",
            "log_level": "error",
            "dependency": "kept",
            "required": False,
            "error": "refused",
        }
    ]


def _time_the_start_check(monkeypatch: pytest.MonkeyPatch) -> list[float]:
    """How long each start-up check took. Only the check is timed: the rest of the start (building
    the S3 client alone) took seconds on a loaded machine."""
    took: list[float] = []
    check = health.check_at_start

    async def timed(
        clients: Mapping[str, object], power_switch: power.DatabasePower | None
    ) -> dict[str, health.Check]:
        started = time.monotonic()
        try:
            return await check(clients, power_switch)
        finally:
            took.append(time.monotonic() - started)

    monkeypatch.setattr(health, "check_at_start", timed)
    return took


async def test_a_hung_store_costs_one_timeout_at_start_and_per_command(
    hung_port: int, monkeypatch: pytest.MonkeyPatch
) -> None:
    settings = make_settings(
        cache_url=f"redis://127.0.0.1:{hung_port}/0",
        store_connect_timeout_seconds=1,
        store_command_timeout_seconds=1,
    )
    took = _time_the_start_check(monkeypatch)
    app = main.create_app(settings)
    with capture_logs() as logs:
        async with LifespanManager(app, startup_timeout=30):
            began = time.monotonic()
            with pytest.raises(TimeoutError):
                await app.state.cache.get("x")
            command = time.monotonic() - began

    [unreachable] = [line for line in logs if line["event"] == "dependency_unreachable"]
    assert unreachable["dependency"] == "cache"
    assert unreachable["error"] == "timeout"
    # One 1 s wait. redis-py's default three retries would make the command take at least 4 s, and
    # the start-up check would reach its own 2 s limit.
    assert len(took) == 1
    assert took[0] < 1.9
    assert command < 3


async def test_the_clean_start_empties_this_workers_number_in_both_stores() -> None:
    kept, cache = store_client("kept"), store_client("cache")
    try:
        await kept.set("left-over", "x")
        await cache.set("left-over", "x")

        await empty_stores([kept, cache])

        assert await kept.dbsize() == 0
        assert await cache.dbsize() == 0
    finally:
        await kept.aclose()
        await cache.aclose()


async def test_three_hung_stores_cost_one_timeout_at_start(
    hung_port: int, monkeypatch: pytest.MonkeyPatch
) -> None:
    hung = f"redis://127.0.0.1:{hung_port}/0"
    settings = make_settings(
        store_url=hung,
        broker_url=hung,
        cache_url=hung,
        store_connect_timeout_seconds=3,
        store_command_timeout_seconds=3,
    )
    took = _time_the_start_check(monkeypatch)
    app = main.create_app(settings)
    with capture_logs() as logs:
        async with LifespanManager(app, startup_timeout=30):
            pass

    unreachable = [line["dependency"] for line in logs if line["event"] == "dependency_unreachable"]
    assert sorted(unreachable) == ["broker", "cache", "kept"]
    # Checked together, each cut at its own 2 s limit: about 2 s. One by one: at least 6 s.
    assert len(took) == 1
    assert took[0] < 5


@pytest.mark.parametrize(
    ("setting", "name"),
    [
        ("store_password", "CONCERT_CORE_STORE_PASSWORD"),
        ("cache_password", "CONCERT_CORE_CACHE_PASSWORD"),
    ],
)
@pytest.mark.parametrize(
    ("password", "reason"),
    [
        ("", "is empty"),
        ("short", "is shorter than 32 characters"),
        ("changeme" + "x" * 30, "is a placeholder"),
    ],
)
def test_production_refuses_a_weak_store_password(
    setting: str, name: str, password: str, reason: str
) -> None:
    settings = make_settings(
        environment="production",
        use_sentry=True,
        sentry_dsn="https://0123456789abcdef0123456789abcdef@o1.ingest.example.invalid/42",
        **PRODUCTION_READY | {setting: password},
    )

    with pytest.raises(config.ProductionCheckError) as caught:
        main.create_app(settings)

    assert caught.value.lines == [f"{name}: the secret {reason}"]


# The image tags of `docker-compose.yml`: a bump of either fails these tests on purpose.
REDIS_VERSION = "8.12.0"


@pytest.mark.parametrize("server", ["kept", "cache"])
async def test_read_server_names_the_real_server_and_its_version(server: str) -> None:
    client = store_client(server)  # type: ignore[arg-type]
    try:
        info = await stores.read_server(client)
    finally:
        await client.aclose()

    assert info == stores.ServerInfo(name="redis", version=REDIS_VERSION)


async def test_each_store_logs_its_server_name_and_version_at_start() -> None:
    app = main.create_app(make_settings())
    with capture_logs() as logs:
        async with LifespanManager(app):
            pass

    server = {"server": "redis", "server_version": REDIS_VERSION}
    common = {"event": "store_server", "log_level": "info"} | server
    assert [line for line in logs if line["event"] == "store_server"] == [
        common | {"store": "kept"},
        common | {"store": "broker"},
        common | {"store": "cache"},
    ]


async def test_a_store_that_is_down_logs_no_server_line_and_the_start_goes_on(
    closed_port: int,
) -> None:
    app = main.create_app(make_settings(store_url=f"redis://127.0.0.1:{closed_port}/0"))
    with capture_logs() as logs:
        async with LifespanManager(app):
            pass

    # The kept store did not answer, so only the two that did are named.
    assert [line["store"] for line in logs if line["event"] == "store_server"] == [
        "broker",
        "cache",
    ]


async def test_a_store_that_fails_its_hello_is_named_in_a_warning_and_the_others_are_logged(
    closed_port: int,
) -> None:
    # It answered the start-up check a moment before: a failure here is only a missing log line
    # (3.14: a store that is down leaves the app serving degraded), never a refused start.
    gone = Redis(host="127.0.0.1", port=closed_port)
    cache = store_client("cache")
    try:
        with capture_logs() as logs:
            await stores.log_servers({"kept": gone, "cache": cache})
    finally:
        await gone.aclose()
        await cache.aclose()

    assert [line for line in logs if line["event"] == "store_server"] == [
        {
            "event": "store_server",
            "log_level": "info",
            "store": "cache",
            "server": "redis",
            "server_version": REDIS_VERSION,
        }
    ]
    assert [line for line in logs if line["event"] == "store_server_unknown"] == [
        {
            "event": "store_server_unknown",
            "log_level": "warning",
            "store": "kept",
            "error": "ConnectionError",
        }
    ]


# "return 1" has this SHA-1 (Redis's own EVALSHA example); computed outside the app.
RETURN_ONE_SHA = "e0e1f9fabfc9d4800c877a703b823ac0578ff8db"


@pytest.mark.xdist_group(SCRIPT_CACHE_GROUP)
async def test_load_scripts_loads_each_script_into_the_server() -> None:
    client = store_client("kept")
    try:
        await client.script_flush()
        assert await client.script_exists(RETURN_ONE_SHA) == [False]

        await stores.load_scripts(client, {"return-one": "return 1"})

        assert await client.script_exists(RETURN_ONE_SHA) == [True]
    finally:
        await client.aclose()


async def test_a_script_the_server_refuses_is_one_error_naming_script_and_server() -> None:
    client = store_client("kept")
    try:
        with pytest.raises(stores.StoreScriptError) as refused:
            await stores.load_scripts(client, {"ok": "return 1", "broken": "this is not lua"})
    finally:
        await client.aclose()

    message = str(refused.value)
    assert 'script "broken"' in message
    assert f"redis {REDIS_VERSION}" in message
    # The good script before it was loaded; the error is about the one that failed.
    assert 'script "ok"' not in message


async def test_a_script_the_server_refuses_stops_the_start(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setitem(stores.SCRIPTS, "broken", "this is not lua")
    app = main.create_app(make_settings())

    with pytest.raises(stores.StoreScriptError, match='script "broken"'):
        async with LifespanManager(app):
            pytest.fail("the app started with a script its store refuses")


async def test_a_dead_kept_store_does_not_stop_the_start_for_its_scripts(
    monkeypatch: pytest.MonkeyPatch, closed_port: int
) -> None:
    # 3.14: a store that is down at start leaves the app serving degraded; there is nothing to
    # check a script against, and redis-py loads it again on first use.
    monkeypatch.setitem(stores.SCRIPTS, "return-one", "return 1")
    app = main.create_app(make_settings(store_url=f"redis://127.0.0.1:{closed_port}/0"))

    async with serving(app) as client:
        assert (await client.get("/no-such-path")).status_code == 404


@pytest.mark.parametrize("server", ["kept", "cache"])
async def test_a_store_keeps_nothing_on_disk(server: str) -> None:
    client = store_client(server)  # type: ignore[arg-type]
    try:
        # `save ""` is no snapshot rule: the image's default (`3600 1 300 100 60 10000`) would load
        # old Seat locks and queue places after a restart (3.11).
        assert await client.config_get("save") == {"save": ""}
        assert await client.config_get("appendonly") == {"appendonly": "no"}
    finally:
        await client.aclose()


@pytest.mark.parametrize("server", ["kept", "cache"])
@pytest.mark.parametrize("password", [None, "not-the-password"])
async def test_a_store_refuses_a_client_with_no_or_a_wrong_password(
    server: str, password: str | None
) -> None:
    host, port = (
        (SERVICES.store_host, SERVICES.store_port)
        if server == "kept"
        else (SERVICES.cache_host, SERVICES.cache_port)
    )
    client = Redis(host=host, port=port, password=password)
    try:
        with pytest.raises(AuthenticationError):
            await client.ping()
    finally:
        await client.aclose()
