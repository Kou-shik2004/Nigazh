import time

import httpx
import pytest
from asgi_lifespan import LifespanManager
from opentelemetry.sdk.metrics.export import InMemoryMetricReader
from structlog.testing import capture_logs

from src.core.stores import create_store
from src.main import create_app
from tests.conftest import BuildApp
from tests.support import counter_value, make_settings


async def test_health_reports_every_dependency_ok(client: httpx.AsyncClient) -> None:
    response = await client.get("/api/health")

    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "ok"
    assert sorted(body["checks"]) == ["broker", "cache", "database", "store"]
    for name, check in body["checks"].items():
        assert check["status"] == "ok", name
        assert isinstance(check["responseTimeMs"], int)
        assert check.get("failure") is None


# --- Optional stores down or hung: the app starts and health says `degraded` (D39) ---

TIMEOUT = 0.3  # seconds, for every store command and health check in these tests


@pytest.mark.parametrize("dependency", ["store", "broker", "cache"])
@pytest.mark.parametrize("how", ["dead", "hung"])
async def test_an_optional_store_that_is_down_or_hung_makes_health_degraded(
    worker_id: str,
    dead_port: int,
    hung_port: int,
    metric_reader: InMemoryMetricReader,
    dependency: str,
    how: str,
) -> None:
    port = dead_port if how == "dead" else hung_port
    settings = make_settings(
        worker_id,
        **{f"{dependency}_url": f"redis://:x@127.0.0.1:{port}/2"},
        store_command_timeout_seconds=TIMEOUT,
        health_check_timeout_seconds=TIMEOUT,
    )
    before = counter_value(metric_reader, "concert.health.failed", dependency=dependency)

    with capture_logs() as logs:
        async with LifespanManager(create_app(settings)) as manager:
            transport = httpx.ASGITransport(app=manager.app)
            async with httpx.AsyncClient(
                transport=transport, base_url="http://testserver"
            ) as client:
                response = await client.get("/api/health")

    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "degraded"
    for name, check in body["checks"].items():
        if name != dependency:
            assert check["status"] == "ok", name
    down = body["checks"][dependency]
    assert set(down) == {"status", "responseTimeMs", "failure"}  # never raw error text
    assert down["status"] == "down"
    assert down["failure"] == ("unreachable" if how == "dead" else "timeout")
    if how == "hung":
        assert 300 <= down["responseTimeMs"] < 1000  # the check's own timeout, not the client's
    warnings = [line for line in logs if line["event"] == "health check failed"]
    assert [(line["dependency"], line["log_level"]) for line in warnings] == [
        (dependency, "warning")
    ]
    assert (
        counter_value(metric_reader, "concert.health.failed", dependency=dependency) == before + 1
    )


async def test_a_dead_database_stops_the_app_at_start_with_a_clear_log_line(
    worker_id: str, dead_port: int
) -> None:
    settings = make_settings(worker_id, db={"host": "127.0.0.1", "port": dead_port})

    with capture_logs() as logs, pytest.raises(OSError):
        async with LifespanManager(create_app(settings)):
            pass

    stopped = [
        line for line in logs if line["event"] == "database unreachable at start-up, stopping"
    ]
    assert len(stopped) == 1
    assert stopped[0]["port"] == dead_port
    assert stopped[0]["log_level"] == "error"


async def test_a_hung_database_stops_the_app_after_the_start_up_timeout(
    worker_id: str, hung_port: int
) -> None:
    settings = make_settings(
        worker_id,
        db={"host": "127.0.0.1", "port": hung_port},
        startup_database_timeout_seconds=0.5,
    )

    with capture_logs() as logs, pytest.raises(TimeoutError):
        async with LifespanManager(create_app(settings)):
            pass

    stopped = [
        line for line in logs if line["event"] == "database unreachable at start-up, stopping"
    ]
    assert [line["kind"] for line in stopped] == ["TimeoutError"]


async def test_a_health_check_has_its_own_timeout_shorter_than_the_clients(
    build_app: BuildApp, hung_port: int
) -> None:
    """The client would wait 5 s; the health check must answer after its own 0.3 s."""
    settings = make_settings(
        "master", store_command_timeout_seconds=5, health_check_timeout_seconds=TIMEOUT
    )
    async with build_app(health_check_timeout_seconds=TIMEOUT) as (app, client):
        app.state.store = create_store(f"redis://:x@127.0.0.1:{hung_port}/2", settings)
        started = time.perf_counter()
        response = await client.get("/api/health")
        elapsed = time.perf_counter() - started
        await app.state.store.aclose()

    assert response.status_code == 200
    assert response.json()["checks"]["store"]["failure"] == "timeout"
    assert 0.3 <= elapsed < 1.5
