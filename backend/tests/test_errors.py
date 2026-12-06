"""Every error leaves in the one shape of low-level 5 (ticket 01-06)."""

import json
import time
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone
from typing import Annotated, Any
from uuid import UUID

import pytest
import sentry_sdk
from fastapi import APIRouter, FastAPI, Path
from pydantic import Field
from sqlalchemy import text
from starlette.exceptions import HTTPException as StarletteHTTPException
from structlog.testing import capture_logs

from src import main
from src.core import database
from src.core.errors import ConflictError, ErrorAction, ServiceUnavailableError
from src.core.models import RequestModel, ResponseModel
from tests.assertions import assert_error
from tests.support import (
    Recording,
    connect_as_master,
    connect_as_migrator,
    make_settings,
    serving,
)

DSN = "https://0123456789abcdef0123456789abcdef@o1.ingest.example.invalid/42"


class Profile(RequestModel):
    first_name: str = Field(max_length=20)


class NewThing(RequestModel):
    name: str = Field(max_length=10)
    profile: Profile
    count: int


class Thing(ResponseModel):
    thing_id: UUID
    name: str
    first_name: str
    count: int
    limit: int
    seen_at: datetime


router = APIRouter(tags=["test"])


# Path parameters are camelCase in the URL, as in low-level 2 (`/shows/{showId}`).
@router.post("/things/{thingId}")
async def create_thing(
    thing_id: Annotated[UUID, Path(alias="thingId")], body: NewThing, limit: int = 10
) -> Thing:
    return Thing(
        thing_id=thing_id,
        name=body.name,
        first_name=body.profile.first_name,
        count=body.count,
        limit=limit,
        seen_at=datetime(2026, 11, 4, 15, 0, tzinfo=timezone(timedelta(hours=5, minutes=30))),
    )


@router.get("/naive-time")
async def naive_time() -> Thing:
    return Thing(
        thing_id=UUID(int=1),
        name="n",
        first_name="f",
        count=0,
        limit=0,
        # Naive on purpose: it must leave as UTC.
        seen_at=datetime(2026, 11, 4, 9, 30),
    )


@router.get("/bug")
async def bug() -> None:
    raise RuntimeError("SELECT secret FROM internals at /app/backend/src/x.py")


def json_lines(capsys: pytest.CaptureFixture[str]) -> list[dict[str, Any]]:
    out = capsys.readouterr().out
    return [json.loads(line) for line in out.splitlines() if line.startswith("{")]


def own_lines(logs: list[Any]) -> list[Any]:
    """Every captured line but the access line (01-07), which records every request's status."""
    return [line for line in logs if line["event"] != "request_finished"]


def with_sql(*statements: str) -> APIRouter:
    """A route that runs the given statements in one transaction as the app user."""
    sql_router = APIRouter(tags=["test"])

    @sql_router.post("/sql")
    async def run(engine: database.Engine) -> None:
        async with engine.begin() as conn:
            for statement in statements:
                await conn.execute(text(statement))

    return sql_router


def build(*routers: APIRouter, **settings: Any) -> FastAPI:
    return main.create_app(make_settings(**settings), routers or [router])


@pytest.fixture
async def client() -> AsyncIterator[Any]:
    async with serving(build()) as http:
        yield http


# Validation


async def test_a_valid_request_passes_trimmed_and_answers_in_camel_case(client: Any) -> None:
    response = await client.post(
        f"/api/v1/things/{UUID(int=7)}?limit=3",
        json={"name": "  Asha  ", "profile": {"firstName": " A "}, "count": 2},
    )

    assert response.status_code == 200
    assert response.json() == {
        "thingId": "00000000-0000-0000-0000-000000000007",
        "name": "Asha",
        "firstName": "A",
        "count": 2,
        "limit": 3,
        # 15:00 in India is 09:30 UTC.
        "seenAt": "2026-11-04T09:30:00Z",
    }


async def test_a_naive_time_leaves_as_utc(client: Any) -> None:
    response = await client.get("/api/v1/naive-time")

    assert response.json()["seenAt"] == "2026-11-04T09:30:00Z"


async def test_every_bad_field_is_one_entry_named_by_its_json_name(client: Any) -> None:
    response = await client.post(
        "/api/v1/things/not-a-uuid?limit=many",
        json={"name": "x" * 11, "profile": {}, "count": "two"},
    )

    body = assert_error(response, 400, "VALIDATION_FAILED")
    fields = sorted(entry["field"] for entry in body["errors"])
    assert fields == ["count", "limit", "name", "profile.firstName", "thingId"]
    assert all(isinstance(entry["error"], str) and entry["error"] for entry in body["errors"])


async def test_a_string_at_its_limit_passes(client: Any) -> None:
    response = await client.post(
        f"/api/v1/things/{UUID(int=7)}",
        json={"name": "x" * 10, "profile": {"firstName": "A"}, "count": 1},
    )

    assert response.status_code == 200


@pytest.mark.parametrize(
    ("body", "field"),
    [
        ({"name": "a\u0000b", "profile": {"firstName": "A"}, "count": 1}, "name"),
        ({"name": "a", "profile": {"firstName": "\u0000"}, "count": 1}, "profile.firstName"),
    ],
)
async def test_a_nul_character_in_a_request_string_is_a_field_error(
    client: Any, body: dict[str, Any], field: str
) -> None:
    # Postgres refuses a NUL in text, so it would be a 500 at the first insert (03-05, found
    # on the Organizer profile and the Venue filter, which already had it).
    response = await client.post(f"/api/v1/things/{UUID(int=7)}", json=body)

    answer = assert_error(response, 400, "VALIDATION_FAILED")
    assert [entry["field"] for entry in answer["errors"]] == [field]


async def test_an_unknown_field_is_refused(client: Any) -> None:
    response = await client.post(
        f"/api/v1/things/{UUID(int=7)}",
        json={"name": "a", "profile": {"firstName": "A"}, "count": 1, "role": "admin"},
    )

    body = assert_error(response, 400, "VALIDATION_FAILED")
    assert [entry["field"] for entry in body["errors"]] == ["role"]


@pytest.mark.parametrize("content", [b"{not json", b""])
async def test_a_body_that_is_not_json_is_one_entry(client: Any, content: bytes) -> None:
    response = await client.post(
        f"/api/v1/things/{UUID(int=7)}",
        content=content,
        headers={"content-type": "application/json"},
    )

    body = assert_error(response, 400, "VALIDATION_FAILED")
    assert [entry["field"] for entry in body["errors"]] == ["body"]


async def test_a_malformed_path_id_never_reaches_the_route() -> None:
    reached: list[str] = []
    probe = APIRouter(tags=["test"])

    @probe.get("/probe/{probeId}")
    async def get_probe(probe_id: Annotated[UUID, Path(alias="probeId")]) -> None:
        reached.append(str(probe_id))

    async with serving(build(probe)) as http:
        response = await http.get("/api/v1/probe/123")

    assert_error(response, 400, "VALIDATION_FAILED")
    assert reached == []


def test_a_request_string_without_a_max_length_is_refused_at_definition() -> None:
    with pytest.raises(TypeError, match=r"Unbounded\.note"):

        class Unbounded(RequestModel):
            note: str


def test_an_optional_request_string_without_a_max_length_is_refused_too() -> None:
    with pytest.raises(TypeError, match=r"MaybeUnbounded\.note"):

        class MaybeUnbounded(RequestModel):
            note: str | None = None


# Paths and methods


async def test_an_unknown_path_is_a_json_404(client: Any) -> None:
    body = assert_error(await client.get("/api/v1/nothing-here"), 404, "NOT_FOUND")

    assert body["errors"] == []
    # Standard 03: `action` is absent unless the client must do something.
    assert "action" not in body


async def test_a_wrong_method_is_a_405_with_allow(client: Any) -> None:
    response = await client.delete("/api/v1/naive-time")

    assert_error(response, 405, "METHOD_NOT_ALLOWED")
    assert response.headers["allow"] == "GET"


async def test_api_routes_live_under_v1_only(client: Any) -> None:
    assert (await client.get("/api/v1/naive-time")).status_code == 200
    assert_error(await client.get("/api/naive-time"), 404, "NOT_FOUND")
    assert_error(await client.get("/naive-time"), 404, "NOT_FOUND")


@pytest.mark.parametrize(
    "path",
    [
        # Below /api: the catch-all (D2).
        "/api/nothing-here",
        "/api/",
        "/api/v1/naive-time/below",
        # Outside /api: Starlette's own 404, through the same handler.
        "/nothing-here",
    ],
)
async def test_every_unknown_path_is_a_json_404(client: Any, path: str) -> None:
    assert_error(await client.get(path), 404, "NOT_FOUND")


async def test_the_405_lists_every_method_of_the_path_in_order() -> None:
    # Four methods over two routes: a set's own order (string hashes change per process) matches
    # the sorted one by chance only once in 24 runs.
    methods = APIRouter(tags=["test"])

    @methods.api_route("/seats", methods=["PUT", "POST"])
    async def write_seats() -> None:
        pass

    @methods.api_route("/seats", methods=["PATCH", "DELETE"])
    async def change_seats() -> None:
        pass

    async with serving(build(methods)) as http:
        response = await http.get("/api/v1/seats")

    assert_error(response, 405, "METHOD_NOT_ALLOWED")
    assert response.headers["allow"] == "DELETE, PATCH, POST, PUT"


async def test_a_wrong_method_on_another_route_of_the_path_still_reaches_it() -> None:
    # The catch-all answers 405 only when no route takes the method.
    methods = APIRouter(tags=["test"])

    @methods.get("/seats")
    async def get_seats() -> dict[str, str]:
        return {"route": "get"}

    @methods.delete("/seats")
    async def delete_seats() -> dict[str, str]:
        return {"route": "delete"}

    async with serving(build(methods)) as http:
        assert (await http.delete("/api/v1/seats")).json() == {"route": "delete"}


async def test_a_library_error_of_another_status_keeps_the_shape() -> None:
    teapot = APIRouter(tags=["test"])

    @teapot.get("/teapot")
    async def brew() -> None:
        raise StarletteHTTPException(418)

    async with serving(build(teapot)) as http:
        body = assert_error(await http.get("/api/v1/teapot"), 418, "IM_A_TEAPOT")

    assert body["message"] == "I'm a Teapot"


async def test_a_typed_error_answers_its_own_code_and_logs_nothing_itself() -> None:
    taken = APIRouter(tags=["test"])

    @taken.post("/seats")
    async def reserve() -> None:
        raise ConflictError(
            "SEAT_TAKEN",
            "Only 3 seats left",
            override=True,
            action=ErrorAction(type="reload", message="Pick again", value="/seats"),
            headers={"Retry-After": "1"},
        )

    app = build(taken)
    with capture_logs() as logs:
        async with serving(app) as http:
            response = await http.post("/api/v1/seats")

    body = assert_error(response, 409, "SEAT_TAKEN")
    assert body == {
        "code": "SEAT_TAKEN",
        "message": "Only 3 seats left",
        "status": 409,
        "override": True,
        "errors": [],
        "action": {"type": "reload", "message": "Pick again", "value": "/seats"},
    }
    assert response.headers["retry-after"] == "1"
    # A client error is recorded by the access line (01-07), not by a line of its own. The start-up
    # warning that telemetry is off (07-03) is not about this request.
    assert [
        line
        for line in own_lines(logs)
        if line["log_level"] in {"warning", "error"} and line["event"] != "telemetry_disabled"
    ] == []


# The database


@pytest.fixture
async def tables() -> AsyncIterator[None]:
    """Two tables named by the convention of `migrations/README.md`, one with an underscore.

    Named `hall`, not `venue`: the real `venue` table exists since 03-01."""
    migrator = await connect_as_migrator()
    try:
        await migrator.execute(
            "CREATE TABLE hall (id int PRIMARY KEY, name text NOT NULL, "
            "CONSTRAINT hall_name_key UNIQUE (name))"
        )
        await migrator.execute(
            "CREATE TABLE hall_seat (id int PRIMARY KEY, hall_id int, seat_label text NOT NULL, "
            "seat_index int NOT NULL, "
            "CONSTRAINT hall_seat_hall_id_fkey FOREIGN KEY (hall_id) REFERENCES hall (id) "
            "ON DELETE RESTRICT, "
            "CONSTRAINT hall_seat_seat_index_check CHECK (seat_index >= 0))"
        )
        await migrator.execute("INSERT INTO hall VALUES (1, 'Hall')")
        yield
        await migrator.execute("DROP TABLE hall_seat, hall")
    finally:
        await migrator.close()


@pytest.mark.usefixtures("tables")
@pytest.mark.parametrize(
    ("statement", "status", "code", "errors"),
    [
        ("INSERT INTO hall VALUES (2, 'Hall')", 409, "HALL_ALREADY_EXISTS", []),
        ("INSERT INTO hall_seat VALUES (1, 99, 'A1', 0)", 400, "HALL_NOT_FOUND", []),
        (
            "INSERT INTO hall_seat VALUES (1, 1, NULL, 0)",
            400,
            "HALL_SEAT_REQUIRED",
            [{"field": "seatLabel", "error": "is required"}],
        ),
        ("INSERT INTO hall_seat VALUES (1, 1, 'A1', -1)", 400, "HALL_SEAT_INVALID", []),
    ],
)
async def test_a_constraint_nobody_translated_answers_by_its_names(
    statement: str, status: int, code: str, errors: list[dict[str, str]]
) -> None:
    async with serving(build(with_sql(statement))) as http:
        response = await http.post("/api/v1/sql")

    body = assert_error(response, status, code)
    assert body["errors"] == errors


@pytest.mark.parametrize(
    "sqlstate",
    [
        "53300",  # too many connections
        "57014",  # statement timeout
        "40P01",  # deadlock
        "40001",  # serialization failure
    ],
)
async def test_a_busy_database_answers_service_busy(sqlstate: str) -> None:
    # Postgres raises the real error with that SQLSTATE; the driver and SQLAlchemy wrap it as usual.
    statement = f"DO $$ BEGIN RAISE EXCEPTION 'busy' USING ERRCODE = '{sqlstate}'; END $$"
    app = build(with_sql(statement))
    with capture_logs() as logs:
        async with serving(app) as http:
            response = await http.post("/api/v1/sql")

    assert_error(response, 503, "SERVICE_BUSY")
    assert response.headers["retry-after"] == "5"
    assert [line for line in logs if line["event"] == "database_busy"] == [
        {"event": "database_busy", "log_level": "warning", "sqlstate": sqlstate}
    ]


async def test_the_pool_timing_out_answers_service_busy() -> None:
    hold = APIRouter(tags=["test"])

    @hold.post("/sql")
    async def two_connections(engine: database.Engine) -> None:
        async with engine.connect(), engine.connect():
            pass

    app = build(
        hold, database_pool_size=1, database_max_overflow=0, database_pool_timeout_seconds=0.2
    )
    async with serving(app) as http:
        response = await http.post("/api/v1/sql")

    assert_error(response, 503, "SERVICE_BUSY")


@pytest.mark.parametrize(
    "statement",
    [
        "SELECT * FROM no_such_table",
        # A unique violation that names no table cannot be translated: it is a bug, not a 409.
        "DO $$ BEGIN RAISE EXCEPTION 'dup' USING ERRCODE = '23505'; END $$",
    ],
)
async def test_a_database_error_nobody_can_translate_stays_a_bug(statement: str) -> None:
    app = build(with_sql(statement))
    async with serving(app, raise_app_exceptions=False) as http:
        response = await http.post("/api/v1/sql")

    assert_error(response, 500, "INTERNAL_SERVER_ERROR")


@asynccontextmanager
async def database_at(app: FastAPI, port: int, **settings: Any) -> AsyncIterator[None]:
    """The database gone after start: it is required at start (01-10), so the routes are given
    an engine on a dead or hung port instead (`fastapi/testing.md`, dependency overrides)."""
    core = make_settings(database_host="127.0.0.1", database_port=port, **settings).core
    engine = database.build_engine(core)
    app.dependency_overrides[database.get_engine] = lambda: engine
    try:
        yield
    finally:
        await engine.dispose()


async def test_a_dead_database_answers_back_soon(closed_port: int) -> None:
    app = build(with_sql("SELECT 1"))
    with capture_logs() as logs:
        async with serving(app) as http, database_at(app, closed_port):
            response = await http.post("/api/v1/sql")

    assert_error(response, 503, "SERVICE_UNAVAILABLE")
    assert response.headers["retry-after"] == "30"
    assert [line for line in logs if line["event"] == "database_unavailable"] == [
        {
            "event": "database_unavailable",
            "log_level": "warning",
            "reason": "ConnectionRefusedError",
        }
    ]


async def test_a_hung_database_answers_back_soon(hung_port: int) -> None:
    app = build(with_sql("SELECT 1"))
    async with (
        serving(app) as http,
        database_at(app, hung_port, database_connect_timeout_seconds=0.3),
    ):
        response = await http.post("/api/v1/sql")

    assert_error(response, 503, "SERVICE_UNAVAILABLE")
    assert response.headers["retry-after"] == "30"


async def test_an_open_breaker_answers_back_soon_at_once(hung_port: int) -> None:
    # F1 of the failure runs: once the database is known to be hung, a request does not wait for
    # it again.
    app = build(with_sql("SELECT 1"))
    with capture_logs() as logs:
        async with (
            serving(app) as http,
            database_at(
                app,
                hung_port,
                database_connect_timeout_seconds=0.3,
                database_breaker_fail_max=1,
            ),
        ):
            await http.post("/api/v1/sql")
            started = time.monotonic()
            response = await http.post("/api/v1/sql")
            elapsed = time.monotonic() - started

    assert_error(response, 503, "SERVICE_UNAVAILABLE")
    assert response.headers["retry-after"] == "30"
    assert elapsed < 0.1
    reasons = [line["reason"] for line in logs if line["event"] == "database_unavailable"]
    assert reasons == ["TimeoutError", "DatabaseUnreachableError"]


@pytest.mark.parametrize("sqlstate", ["08006", "57P01", "57P03"])
async def test_a_server_going_away_answers_back_soon(sqlstate: str) -> None:
    statement = f"DO $$ BEGIN RAISE EXCEPTION 'gone' USING ERRCODE = '{sqlstate}'; END $$"
    async with serving(build(with_sql(statement))) as http:
        response = await http.post("/api/v1/sql")

    assert_error(response, 503, "SERVICE_UNAVAILABLE")
    assert response.headers["retry-after"] == "30"


async def test_no_row_where_one_was_expected_is_a_404() -> None:
    one = APIRouter(tags=["test"])

    @one.post("/sql")
    async def exactly_one(engine: database.Engine) -> None:
        async with engine.connect() as conn:
            (await conn.execute(text("SELECT 1 WHERE false"))).one()

    async with serving(build(one)) as http:
        assert_error(await http.post("/api/v1/sql"), 404, "NOT_FOUND")


async def test_a_pooled_connection_killed_from_outside_answers_back_soon() -> None:
    # No SQLSTATE here: the socket is simply gone, which only `connection_invalidated` shows.
    pids = APIRouter(tags=["test"])

    @pids.post("/pid")
    async def backend_pid(engine: database.Engine) -> int:
        async with engine.connect() as conn:
            pid: int = (await conn.execute(text("SELECT pg_backend_pid()"))).scalar_one()
            return pid

    @pids.post("/sql")
    async def select_one(engine: database.Engine) -> None:
        async with engine.connect() as conn:
            await conn.execute(text("SELECT 1"))

    app = build(pids, database_pool_pre_ping=False, database_pool_size=1, database_max_overflow=0)
    async with serving(app) as http:
        pid = (await http.post("/api/v1/pid")).json()
        master = await connect_as_master()
        try:
            assert await master.fetchval("SELECT pg_terminate_backend($1)", pid) is True
        finally:
            await master.close()
        response = await http.post("/api/v1/sql")

    assert_error(response, 503, "SERVICE_UNAVAILABLE")


async def test_a_connection_lost_mid_request_answers_back_soon() -> None:
    app = build(with_sql("SELECT pg_terminate_backend(pg_backend_pid())"))
    async with serving(app) as http:
        response = await http.post("/api/v1/sql")

    assert_error(response, 503, "SERVICE_UNAVAILABLE")


# Bugs, logs and Sentry


def sentry_on(
    app_settings: dict[str, Any] | None = None, *routers: APIRouter
) -> tuple[FastAPI, Recording]:
    app = build(*routers, **({"use_sentry": True, "sentry_dsn": DSN} | (app_settings or {})))
    client = sentry_sdk.get_client()
    recording = Recording()
    client.transport = recording
    return app, recording


async def test_a_bug_is_a_fixed_500_logged_once_and_sent_to_sentry_once(
    capsys: pytest.CaptureFixture[str],
) -> None:
    # No capture_logs here: it skips the hand-over to stdlib logging that Sentry listens to.
    app, recording = sentry_on({"log_format": "json"})
    async with serving(app) as http:
        capsys.readouterr()
        response = await http.get("/api/v1/bug")
    sentry_sdk.flush()

    body = assert_error(response, 500, "INTERNAL_SERVER_ERROR")
    assert body["message"] == "Something went wrong on our side. Please try again."
    assert "secret" not in response.text and "internals" not in response.text
    errors = [line for line in json_lines(capsys) if line["level"] == "error"]
    assert [(line["event"], line["logger"]) for line in errors] == [
        ("unhandled_error", "src.core.errors"),
        ("request_finished", "access"),
    ]
    [event] = recording.of(response.headers["x-request-id"])
    # The event carries the exception itself, with its traceback.
    [exception] = event["exception"]["values"]
    assert exception["type"] == "RuntimeError"
    assert exception["stacktrace"]["frames"][-1]["function"] == "bug"


async def test_an_operational_error_is_a_warning_and_never_reaches_sentry(
    capsys: pytest.CaptureFixture[str], closed_port: int
) -> None:
    app, recording = sentry_on({"log_format": "json"}, with_sql("SELECT 1"))
    async with serving(app) as http, database_at(app, closed_port):
        capsys.readouterr()
        response = await http.post("/api/v1/sql")
    sentry_sdk.flush()

    assert response.status_code == 503
    levels = {line["event"]: line["level"] for line in json_lines(capsys)}
    assert levels["database_unavailable"] == "warning"
    # The 503's access line is at error (low-level 7), and Sentry ignores the access logger.
    assert levels["request_finished"] == "error"
    assert recording.of(response.headers["x-request-id"]) == []


async def test_a_typed_503_from_a_service_never_reaches_sentry() -> None:
    paused = APIRouter(tags=["test"])

    @paused.post("/reserve")
    async def reserve() -> None:
        raise ServiceUnavailableError("BOOKING_PAUSED", "Booking is paused")

    app, recording = sentry_on(None, paused)
    async with serving(app) as http:
        response = await http.post("/api/v1/reserve")
    sentry_sdk.flush()

    assert_error(response, 503, "BOOKING_PAUSED")
    assert recording.of(response.headers["x-request-id"]) == []


# The OpenAPI document


def test_the_openapi_document_shows_400_and_never_422() -> None:
    document = build().openapi()

    operations = [operation for path in document["paths"].values() for operation in path.values()]
    # The three test routes, `GET /me` (02-02), the two Venue routes (03-01), the two profile
    # routes (03-02), the Admin's three routes over them (03-03), `GET /admin/actions` (03-04)
    # `POST /organizer/shows` (03-05), the Organizer's list, read and edit of a Show (03-06) and
    # the Show page and the seat map (03-07), the Buyer's list (03-08), the health route (01-10),
    # the reserve route (05-04), the Reservation's read and release (05-06) and Clerk's webhook
    # (08-03), `POST /payments` (09-02), the payment's read and checkout result (09-04), and
    # Razorpay's webhook (09-05), the Buyer's list and read of Bookings (09-07), and the ticket
    # PDF (09-08), the seat map's stream (11-01), and the Organizer's sales and their stream
    # (11-04), and the Buyer list (11-05), the queue's join and place stream (12-03, 12-04), and
    # the Admin's read and edit of a Show (12-07), the Admin's failed-refunds list and retry
    # (13-04), the Buyer's cancel and refund request (13-06), and the person's own deletion
    # (V1.1 03).
    assert len(operations) == 52
    for operation in operations:
        assert "422" not in operation["responses"]
        assert operation["responses"]["400"]["content"]["application/json"]["schema"] == {
            "$ref": "#/components/schemas/ErrorBody"
        }
    schemas = document["components"]["schemas"]
    assert "HTTPValidationError" not in schemas
    assert "ValidationError" not in schemas
    assert sorted(schemas["ErrorBody"]["required"]) == [
        "code",
        "errors",
        "message",
        "override",
        "status",
    ]
