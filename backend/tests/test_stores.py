"""The three store clients: each reaches its own server and database number (ticket 01-05)."""

import time

import pytest
from asgi_lifespan import LifespanManager
from redis.exceptions import AuthenticationError, TimeoutError
from structlog.testing import capture_logs

from src import main
from src.core import config
from tests.support import (
    PRODUCTION_READY,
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
    # Three different numbers, so a swapped URL writes to the wrong one (13 to 15 are kept for this
    # test).
    settings = make_settings(
        store_url=f"{KEPT}/13", broker_url=f"{KEPT}/14", cache_url=f"{CACHE}/15"
    )
    key = f"probe:{WORKER}"
    async with running(settings) as (app, _):
        await app.state.store.set(key, "store")
        await app.state.broker.set(key, "broker")
        await app.state.cache.set(key, "cache")

    for server, db, value in [
        ("kept", 13, b"store"),
        ("kept", 14, b"broker"),
        ("cache", 15, b"cache"),
    ]:
        client = store_client(server, db)  # type: ignore[arg-type]
        try:
            assert await client.getdel(key) == value, (server, db)
        finally:
            await client.aclose()


async def test_the_start_up_lines_read_back_each_client() -> None:
    settings = make_settings(
        store_url=f"{KEPT}/13",
        broker_url=f"{KEPT}/14",
        cache_url=f"{CACHE}/15",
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
            "db": 13,
            "command_timeout_seconds": 0.9,
        },
        common
        | {
            "store": "broker",
            "host": SERVICES.store_host,
            "port": SERVICES.store_port,
            "db": 14,
            "command_timeout_seconds": 0.9,
        },
        common
        | {
            "store": "cache",
            "host": SERVICES.cache_host,
            "port": SERVICES.cache_port,
            "db": 15,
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


async def test_a_hung_store_costs_one_timeout_at_start_and_per_command(hung_port: int) -> None:
    settings = make_settings(
        cache_url=f"redis://127.0.0.1:{hung_port}/0",
        store_connect_timeout_seconds=0.3,
        store_command_timeout_seconds=0.3,
    )
    app = main.create_app(settings)
    with capture_logs() as logs:
        started = time.monotonic()
        async with LifespanManager(app):
            start_up = time.monotonic() - started
            began = time.monotonic()
            with pytest.raises(TimeoutError):
                await app.state.cache.get("x")
            command = time.monotonic() - began

    [unreachable] = [line for line in logs if line["event"] == "dependency_unreachable"]
    assert unreachable["dependency"] == "cache"
    assert unreachable["error"] == "timeout"
    # redis-py's default three retries would take at least 1.2 s here; with none it is one 0.3 s
    # wait.
    assert start_up < 0.9
    assert command < 0.9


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


async def test_three_hung_stores_cost_one_timeout_at_start(hung_port: int) -> None:
    hung = f"redis://127.0.0.1:{hung_port}/0"
    settings = make_settings(
        store_url=hung,
        broker_url=hung,
        cache_url=hung,
        store_connect_timeout_seconds=0.3,
        store_command_timeout_seconds=0.3,
    )
    app = main.create_app(settings)
    with capture_logs() as logs:
        started = time.monotonic()
        async with LifespanManager(app):
            start_up = time.monotonic() - started

    unreachable = [line["dependency"] for line in logs if line["event"] == "dependency_unreachable"]
    assert sorted(unreachable) == ["broker", "cache", "kept"]
    # Checked together: one by one would take at least 0.9 s.
    assert start_up < 0.8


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
