"""The health route, the start-up check and draining (ticket 01-10; 3.14, D39; standard 07)."""

import asyncio
import json
import signal
import time
from collections.abc import AsyncIterator, Iterator
from types import FrameType
from typing import Any

import pytest
from asgi_lifespan import LifespanManager
from fastapi import FastAPI
from sqlalchemy.ext.asyncio import AsyncEngine
from structlog.testing import capture_logs

from src import main
from src.core import database, health
from tests.assertions import assert_error
from tests.support import make_settings, serving

DEAD_STORE = "redis://127.0.0.1:{port}/0"


def report(body: dict[str, Any]) -> dict[str, Any]:
    """The body without the values that change per call (checked on their own below)."""
    checks = {
        name: {key: value for key, value in check.items() if key != "responseTimeMs"}
        for name, check in body["checks"].items()
    }
    return {"status": body["status"], "environment": body["environment"], "checks": checks}


UP = {"status": "up", "error": None}


async def test_all_up_is_200_ok() -> None:
    async with serving(main.create_app(make_settings())) as http:
        response = await http.get("/api/health")

    assert response.status_code == 200
    body = response.json()
    assert report(body) == {
        "status": "ok",
        "environment": "test",
        "checks": {"database": UP, "kept": UP, "broker": UP, "cache": UP},
    }
    assert body["timestamp"].endswith("Z")
    for check in body["checks"].values():
        assert isinstance(check["responseTimeMs"], float)
        assert 0 <= check["responseTimeMs"] < 2000


@pytest.mark.parametrize(
    ("setting", "names"),
    [
        # The broker is on the kept store's server, its own client (3.11).
        ("store_url", ["kept"]),
        ("broker_url", ["broker"]),
        ("cache_url", ["cache"]),
    ],
)
async def test_a_dead_optional_store_is_200_degraded(
    closed_port: int, setting: str, names: list[str]
) -> None:
    app = main.create_app(make_settings(**{setting: DEAD_STORE.format(port=closed_port)}))
    async with serving(app) as http:
        with capture_logs() as logs:
            response = await http.get("/api/health")

    assert response.status_code == 200
    body = report(response.json())
    assert body["status"] == "degraded"
    for name, check in body["checks"].items():
        assert check == ({"status": "down", "error": "refused"} if name in names else UP), name
    [failed] = [line for line in logs if line["event"] == "health_check_failed"]
    assert isinstance(failed.pop("response_time_ms"), float)
    assert failed == {
        "event": "health_check_failed",
        "log_level": "warning",
        "dependency": names[0],
        "error": "refused",
    }


async def test_a_hung_store_is_reported_as_a_timeout_within_its_own_limit(hung_port: int) -> None:
    app = main.create_app(
        make_settings(
            cache_url=DEAD_STORE.format(port=hung_port),
            store_connect_timeout_seconds=10,
            store_command_timeout_seconds=10,
        )
    )
    async with serving(app) as http:
        began = time.monotonic()
        response = await http.get("/api/health")
        took = time.monotonic() - began

    assert response.status_code == 200
    assert report(response.json())["checks"]["cache"] == {"status": "down", "error": "timeout"}
    # The check's own 2 s limit, not the client's 10 s. Wide above: a loaded machine took 3.9 s.
    assert 1.9 < took < 6


async def test_a_check_answers_at_its_limit_even_when_cancelling_it_is_slow() -> None:
    # Found in the app run: a paused Postgres held the answer 4 s, because asyncpg cancels a
    # running query by sending the server a cancel request, which waits too. A real paused server
    # cannot be made here, so this check behaves the same way.
    cleaned: list[str] = []

    async def slow_to_cancel(_client: object) -> None:
        try:
            await asyncio.sleep(30)
        except asyncio.CancelledError:
            await asyncio.sleep(1)
            cleaned.append("done")
            raise

    began = time.monotonic()
    check = await health._run(health.Dependency("slow", required=False, check=slow_to_cancel), None)
    took = time.monotonic() - began

    assert (check.status, check.error) == ("down", "timeout")
    assert 1.9 < took < 2.5
    # The clean-up still runs to its end, after the answer.
    await asyncio.sleep(1.2)
    assert cleaned == ["done"]


def engine_on(port: int, **settings: Any) -> AsyncEngine:
    core = make_settings(database_host="127.0.0.1", database_port=port, **settings).core
    return database.build_engine(core)


@pytest.fixture
async def app() -> AsyncIterator[FastAPI]:
    yield main.create_app(make_settings())


async def test_a_dead_database_is_503_down(app: FastAPI, closed_port: int) -> None:
    dead = engine_on(closed_port)
    app.dependency_overrides[database.get_engine] = lambda: dead
    async with serving(app) as http:
        response = await http.get("/api/health")
    await dead.dispose()

    assert response.status_code == 503
    body = report(response.json())
    assert body["status"] == "down"
    assert body["checks"]["database"] == {"status": "down", "error": "refused"}
    assert body["checks"]["kept"] == UP


async def test_a_failed_probe_is_an_error_access_line_and_a_good_one_is_debug(
    capsys: pytest.CaptureFixture[str], closed_port: int
) -> None:
    # Low-level 7: a successful probe says nothing at info; a failing one must be seen.
    app = main.create_app(make_settings(log_format="json", log_level="DEBUG"))
    dead = engine_on(closed_port)
    async with serving(app) as http:
        await http.get("/api/health")
        app.dependency_overrides[database.get_engine] = lambda: dead
        await http.get("/api/health")
    await dead.dispose()

    lines = [json.loads(line) for line in capsys.readouterr().out.splitlines() if line[:1] == "{"]
    access = [
        (line["status"], line["level"]) for line in lines if line["event"] == "request_finished"
    ]
    assert access == [(200, "debug"), (503, "error")]


async def test_a_hung_database_is_503_with_a_timeout(app: FastAPI, hung_port: int) -> None:
    hung = engine_on(hung_port, database_connect_timeout_seconds=30)
    app.dependency_overrides[database.get_engine] = lambda: hung
    async with serving(app) as http:
        began = time.monotonic()
        response = await http.get("/api/health")
        took = time.monotonic() - began
    await hung.dispose()

    assert response.status_code == 503
    assert report(response.json())["checks"]["database"] == {"status": "down", "error": "timeout"}
    # The probe gives up after 2 s; the wrong behaviour is waiting out the 30 s connect timeout. The
    # upper bound leaves room for a loaded runner (2 Dec: 2.95 s on GitHub's free runner).
    assert 1.9 < took < 10


async def test_a_full_pool_is_a_database_timeout() -> None:
    app = main.create_app(
        make_settings(
            database_pool_size=1, database_max_overflow=0, database_pool_timeout_seconds=0.2
        )
    )
    async with serving(app) as http, app.state.engine.connect():
        # The only connection is held, so the check waits on the pool.
        response = await http.get("/api/health")

    assert response.status_code == 503
    assert report(response.json())["checks"]["database"] == {"status": "down", "error": "timeout"}


async def test_a_database_that_refuses_the_password_is_an_error(app: FastAPI) -> None:
    refused = database.build_engine(
        make_settings(database_password="not-the-password").core  # noqa: S106
    )
    app.dependency_overrides[database.get_engine] = lambda: refused
    async with serving(app) as http:
        response = await http.get("/api/health")
    await refused.dispose()

    assert response.status_code == 503
    assert report(response.json())["checks"]["database"] == {"status": "down", "error": "error"}


async def test_a_wrong_store_password_is_an_error_not_a_refusal() -> None:
    # A wrong password on purpose, not a secret.
    app = main.create_app(make_settings(cache_password="not-the-password"))  # noqa: S106
    async with serving(app) as http:
        response = await http.get("/api/health")

    assert report(response.json())["checks"]["cache"] == {"status": "down", "error": "error"}


async def test_no_raw_error_text_reaches_the_answer(closed_port: int) -> None:
    app = main.create_app(make_settings(cache_url=DEAD_STORE.format(port=closed_port)))
    async with serving(app) as http:
        text = (await http.get("/api/health")).text

    assert "Connection refused" not in text
    assert "Errno" not in text
    assert str(closed_port) not in text


async def test_the_health_route_takes_only_get() -> None:
    async with serving(main.create_app(make_settings())) as http:
        response = await http.post("/api/health")

    assert_error(response, 405, "METHOD_NOT_ALLOWED")
    assert response.headers["allow"] == "GET"


# Start-up (3.14: one list for start-up and health)


async def test_a_dead_database_at_start_stops_the_app_with_one_clear_line(
    closed_port: int,
) -> None:
    app = main.create_app(make_settings(database_host="127.0.0.1", database_port=closed_port))
    with capture_logs() as logs, pytest.raises(RuntimeError, match="database"):
        async with LifespanManager(app):
            pass

    events = [line["event"] for line in logs]
    assert [line for line in logs if line["event"] == "dependency_unreachable"] == [
        {
            "event": "dependency_unreachable",
            "log_level": "error",
            "dependency": "database",
            "required": True,
            "error": "refused",
        }
    ]
    assert "app_started" not in events


async def test_a_dead_store_at_start_is_an_error_line_and_the_app_starts(closed_port: int) -> None:
    app = main.create_app(make_settings(cache_url=DEAD_STORE.format(port=closed_port)))
    with capture_logs() as logs:
        async with LifespanManager(app):
            pass

    assert [line for line in logs if line["event"] == "dependency_unreachable"] == [
        {
            "event": "dependency_unreachable",
            "log_level": "error",
            "dependency": "cache",
            "required": False,
            "error": "refused",
        }
    ]
    assert "app_started" in [line["event"] for line in logs]


# Draining (3.14: the lifespan chains Uvicorn's SIGTERM handler)


@pytest.fixture
def recorded_sigterm() -> Iterator[list[int]]:
    """Stands in for Uvicorn's handler, installed before the lifespan as Uvicorn's is."""
    received: list[int] = []

    def uvicorn_like(signum: int, _frame: FrameType | None) -> None:
        received.append(signum)

    before = signal.signal(signal.SIGTERM, uvicorn_like)
    yield received
    signal.signal(signal.SIGTERM, before)


async def test_sigterm_drains_and_still_reaches_uvicorns_handler(
    recorded_sigterm: list[int],
) -> None:
    async with serving(main.create_app(make_settings())) as http:
        assert (await http.get("/api/health")).status_code == 200
        signal.raise_signal(signal.SIGTERM)
        response = await http.get("/api/health")

    assert recorded_sigterm == [signal.SIGTERM]
    assert response.status_code == 503
    body = response.json()
    assert body.pop("timestamp").endswith("Z")
    assert body == {"status": "draining", "environment": "test", "checks": {}}


async def test_the_previous_handler_is_put_back_after_shutdown(
    recorded_sigterm: list[int],
) -> None:
    before = signal.getsignal(signal.SIGTERM)
    async with LifespanManager(main.create_app(make_settings())):
        assert signal.getsignal(signal.SIGTERM) is not before

    assert signal.getsignal(signal.SIGTERM) is before


class RecordedEngine:
    def __init__(self, engine: AsyncEngine, closed: list[str]) -> None:
        self.engine, self.closed = engine, closed

    async def dispose(self) -> None:
        self.closed.append("engine")
        await self.engine.dispose()


async def test_clients_close_in_reverse_order_of_opening() -> None:
    app = main.create_app(make_settings())
    closed: list[str] = []
    async with LifespanManager(app):
        for name in ["store", "broker", "cache"]:
            client = getattr(app.state, name)
            original = client.aclose

            async def aclose(name: str = name, original: Any = original) -> None:
                closed.append(name)
                await original()

            client.aclose = aclose
        # AsyncEngine's attributes are read-only; the lifespan closes what `app.state` holds.
        app.state.engine = RecordedEngine(app.state.engine, closed)

    # Opened: engine, kept store, broker, cache (main.py).
    assert closed == ["cache", "broker", "store", "engine"]
