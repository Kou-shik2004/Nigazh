"""The request context and the access line (ticket 01-07; low-level 3 D13, low-level 7).

These tests read the JSON lines the app writes to stdout: `capture_logs` leaves out the processors,
`merge_contextvars` among them, so only the real output shows what a request bound.
"""

import json
from typing import Annotated, Any
from uuid import UUID

import pytest
import structlog
from fastapi import APIRouter, FastAPI, Path, Response
from fastapi.routing import APIRoute
from sqlalchemy import text

from src import main
from src.core import config, database
from tests.support import PRODUCTION_READY, make_settings, serving

router = APIRouter(tags=["test"])


@router.get("/shows/{showId}")
async def show(show_id: Annotated[str, Path(alias="showId")]) -> dict[str, str]:
    structlog.get_logger("src.shows.service").info("show_read")
    return {"ok": "yes"}


@router.get("/sql")
async def run_sql(engine: database.Engine) -> None:
    async with engine.connect() as conn:
        await conn.execute(text("SELECT 1"))


@router.get("/bug")
async def bug() -> None:
    raise RuntimeError("boom")


async def health(response: Response, down: bool = False) -> None:
    response.status_code = 503 if down else 200


def build(**settings: Any) -> FastAPI:
    values = {"log_format": "json", "log_level": "DEBUG"} | settings
    app = main.create_app(make_settings(**values), [router])
    # A stand-in at the system path until the real health route (01-10); first, so the
    # catch-all does not take it.
    app.router.routes.insert(0, APIRoute("/api/health", health, tags=["test"]))
    return app


def lines(capsys: pytest.CaptureFixture[str]) -> list[dict[str, Any]]:
    return [
        json.loads(line) for line in capsys.readouterr().out.splitlines() if line.startswith("{")
    ]


def access(capsys: pytest.CaptureFixture[str]) -> list[dict[str, Any]]:
    return [line for line in lines(capsys) if line["event"] == "request_finished"]


# The request ID


async def test_each_request_gets_its_own_id_and_an_incoming_one_is_never_taken(
    capsys: pytest.CaptureFixture[str],
) -> None:
    incoming = "11111111-1111-4111-8111-111111111111"
    async with serving(build()) as http:
        capsys.readouterr()
        first = await http.get("/api/v1/shows/s1", headers={"X-Request-ID": incoming})
        second = await http.get("/api/v1/nothing-here")

    ids = [first.headers["x-request-id"], second.headers["x-request-id"]]
    assert all(UUID(value).version == 4 for value in ids)
    assert ids[0] != ids[1]
    assert incoming not in ids
    assert [line["request_id"] for line in access(capsys)] == ids


async def test_a_line_inside_a_route_carries_the_request_and_its_route_template(
    capsys: pytest.CaptureFixture[str],
) -> None:
    async with serving(build()) as http:
        capsys.readouterr()
        response = await http.get("/api/v1/shows/s1", headers={"X-Amz-Cf-Id": "cf-abc=="})

    [read] = [line for line in lines(capsys) if line["event"] == "show_read"]
    assert read["request_id"] == response.headers["x-request-id"]
    assert read["route"] == "/api/v1/shows/{showId}"
    assert read["method"] == "GET"
    assert read["cf_id"] == "cf-abc=="
    assert read["client_ip"] == "127.0.0.1"


async def test_a_sql_line_carries_the_request_id(capsys: pytest.CaptureFixture[str]) -> None:
    async with serving(build(environment="development")) as http:
        capsys.readouterr()
        response = await http.get("/api/v1/sql")

    [sql] = [line for line in lines(capsys) if line["event"] == "sql"]
    assert sql["request_id"] == response.headers["x-request-id"]
    assert sql["route"] == "/api/v1/sql"


async def test_nothing_stays_bound_after_the_request() -> None:
    async with serving(build()) as http:
        await http.get("/api/v1/shows/s1")

    assert structlog.contextvars.get_contextvars() == {}


# The client IP


@pytest.mark.parametrize(
    ("header", "expected"),
    [
        ("198.51.100.7:46532", "198.51.100.7"),
        ("2001:db8::1:46532", "2001:db8::1"),
        # Not an address: the connection's address instead (the value goes into logs and keys).
        ("not-an-ip:1", "127.0.0.1"),
        (None, "127.0.0.1"),
    ],
)
async def test_cloudfront_mode_reads_the_viewer_address(
    capsys: pytest.CaptureFixture[str], header: str | None, expected: str
) -> None:
    headers = {"CloudFront-Viewer-Address": header} if header else {}
    async with serving(build(client_ip_source="cloudfront")) as http:
        capsys.readouterr()
        await http.get("/api/v1/shows/s1", headers=headers)

    [line] = access(capsys)
    assert line["client_ip"] == expected


async def test_connection_mode_ignores_the_header(capsys: pytest.CaptureFixture[str]) -> None:
    async with serving(build(client_ip_source="connection")) as http:
        capsys.readouterr()
        await http.get("/api/v1/shows/s1", headers={"CloudFront-Viewer-Address": "198.51.100.7:1"})

    [line] = access(capsys)
    assert line["client_ip"] == "127.0.0.1"


def test_production_refuses_the_connection_address() -> None:
    settings = make_settings(
        environment="production",
        use_sentry=True,
        sentry_dsn="https://0123456789abcdef0123456789abcdef@o1.ingest.example.invalid/42",
        **PRODUCTION_READY | {"client_ip_source": "connection"},
    )

    with pytest.raises(config.ProductionCheckError) as caught:
        main.create_app(settings)

    assert caught.value.lines == [
        "CONCERT_CORE_CLIENT_IP_SOURCE: must be cloudfront in production (behind CloudFront)"
    ]


# The access line


async def test_the_access_line_has_every_field(capsys: pytest.CaptureFixture[str]) -> None:
    async with serving(build()) as http:
        capsys.readouterr()
        response = await http.get(
            "/api/v1/shows/s1", headers={"User-Agent": "u" * 201, "X-Amz-Cf-Id": "cf-1"}
        )

    [line] = access(capsys)
    duration = line.pop("duration_ms")
    assert isinstance(duration, float) and duration >= 0
    line.pop("timestamp")
    assert line == {
        "event": "request_finished",
        "level": "info",
        "logger": "access",
        "service": "api",
        "environment": "test",
        "release": "test-release",
        "request_id": response.headers["x-request-id"],
        "cf_id": "cf-1",
        "client_ip": "127.0.0.1",
        "method": "GET",
        "route": "/api/v1/shows/{showId}",
        "status": 200,
        "user_agent": "u" * 200,
    }


@pytest.mark.parametrize(
    ("path", "status", "level", "route"),
    [
        ("/api/v1/shows/s1", 200, "info", "/api/v1/shows/{showId}"),
        # 400 is the first status of the warning class.
        ("/api/health?down=maybe", 400, "warning", "/api/health"),
        # An unknown API path is answered by the catch-all (D2), so its template is logged.
        ("/api/v1/nothing-here", 404, "warning", "/api/{path:path}"),
        ("/api/v1/bug", 500, "error", "/api/v1/bug"),
        # A health probe that succeeds says nothing at info (low-level 7); one that fails does.
        ("/api/health", 200, "debug", "/api/health"),
        ("/api/health?down=true", 503, "error", "/api/health"),
    ],
)
async def test_the_level_follows_the_status(
    capsys: pytest.CaptureFixture[str], path: str, status: int, level: str, route: str | None
) -> None:
    async with serving(build(), raise_app_exceptions=False) as http:
        capsys.readouterr()
        response = await http.get(path)

    assert response.status_code == status
    [line] = access(capsys)
    assert (line["status"], line["level"], line["route"]) == (status, level, route)


async def test_a_short_user_agent_is_kept_whole(capsys: pytest.CaptureFixture[str]) -> None:
    async with serving(build()) as http:
        capsys.readouterr()
        await http.get("/api/v1/shows/s1", headers={"User-Agent": "u" * 200})

    [line] = access(capsys)
    assert line["user_agent"] == "u" * 200


async def test_no_line_holds_a_token_or_a_cookie(capsys: pytest.CaptureFixture[str]) -> None:
    jwt_like = "eyJhbGciOiJSUzI1NiJ9.secret-payload.secret-signature"
    async with serving(build(environment="development")) as http:
        capsys.readouterr()
        for path in ["/api/v1/shows/s1", "/api/v1/sql", "/api/v1/nothing-here"]:
            await http.get(
                path,
                headers={"Authorization": f"Bearer {jwt_like}", "Cookie": f"__session={jwt_like}"},
            )

    out = json.dumps(lines(capsys))
    assert "secret-payload" not in out
    assert "secret-signature" not in out
