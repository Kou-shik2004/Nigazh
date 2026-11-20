import httpx
import pytest
from fastapi import FastAPI
from sqlalchemy.ext.asyncio import create_async_engine
from structlog.testing import capture_logs

from tests.assertions import assert_error
from tests.conftest import BuildApp
from tests.support import make_settings

# --- Our own typed errors and the library's validation, 404 and 405 ---


async def test_a_typed_error_leaves_in_the_shared_shape(build_app: BuildApp) -> None:
    async with build_app() as (_, client):
        response = await client.get("/api/_test/typed")

    body = assert_error(response, 404, "THING_NOT_FOUND")
    assert body == {
        "code": "THING_NOT_FOUND",
        "message": "Not found.",
        "status": 404,
        "override": False,
        "errors": [],
        "action": None,
    }


async def test_validation_errors_answer_400_with_one_entry_per_field_in_camel_case(
    build_app: BuildApp,
) -> None:
    async with build_app() as (_, client):
        response = await client.post("/api/_test/echo", json={"name": "x" * 11, "ticketLimit": 0})

    body = assert_error(response, 400, "VALIDATION_FAILED")
    fields = {entry["field"]: entry["error"] for entry in body["errors"]}
    assert fields == {
        "name": "String should have at most 10 characters",
        "ticketLimit": "Input should be greater than or equal to 1",
    }


@pytest.mark.parametrize(
    ("path", "field"),
    [
        ("/api/_test/items/not-a-uuid", "itemId"),
        ("/api/_test/items/" + "0" * 8 + "-0000-0000-0000-" + "0" * 12 + "?page=x", "page"),
    ],
)
async def test_a_bad_path_or_query_value_names_the_field_without_its_location(
    build_app: BuildApp, path: str, field: str
) -> None:
    async with build_app() as (_, client):
        response = await client.get(path)

    body = assert_error(response, 400, "VALIDATION_FAILED")
    assert [entry["field"] for entry in body["errors"]] == [field]


async def test_a_body_that_is_not_json_answers_400_validation_failed(build_app: BuildApp) -> None:
    async with build_app() as (_, client):
        response = await client.post(
            "/api/_test/echo", content=b"{not json", headers={"content-type": "application/json"}
        )

    body = assert_error(response, 400, "VALIDATION_FAILED")
    assert [entry["field"] for entry in body["errors"]] == ["body"]


async def test_an_unknown_field_is_refused_and_strings_are_trimmed(build_app: BuildApp) -> None:
    async with build_app() as (_, client):
        refused = await client.post(
            "/api/_test/echo", json={"name": "a", "ticketLimit": 1, "role": "admin"}
        )
        trimmed = await client.post("/api/_test/echo", json={"name": "  Ana  ", "ticketLimit": 2})

    body = assert_error(refused, 400, "VALIDATION_FAILED")
    assert [entry["field"] for entry in body["errors"]] == ["role"]
    assert trimmed.json() == {"name": "Ana", "ticketLimit": 2}


# --- A bug: 500 with a fixed safe message, logged once with the request ID ---


async def test_a_bug_answers_500_with_a_safe_message_and_is_logged_once(
    build_app: BuildApp,
) -> None:
    async with build_app() as (_, client):
        with capture_logs(
            processors=[__import__("structlog").contextvars.merge_contextvars]
        ) as logs:
            response = await client.get("/api/_test/bug")

    body = assert_error(response, 500, "INTERNAL_SERVER_ERROR")
    assert body["message"] == "Something went wrong on our side. Try again in a moment."
    for leak in ("hunter2", "/srv/app", "RuntimeError", "secret internals", "Traceback"):
        assert leak not in response.text
    errors = [
        line for line in logs if line["log_level"] == "error" and line["event"] == "unhandled error"
    ]
    assert len(errors) == 1
    assert errors[0]["request_id"] == response.headers["x-request-id"]
    assert errors[0]["route"] == "/api/_test/bug"
    assert "hunter2" in repr(
        errors[0]["exc_info"]
    )  # the log keeps the full error; the client never sees it


# --- Database errors, decided by SQLSTATE and constraint name ---


@pytest.mark.parametrize(
    ("kind", "status", "code"),
    [
        ("unique", 409, "VENUE_ALREADY_EXISTS"),
        ("fk", 400, "VENUE_NOT_FOUND"),
        ("notnull", 400, "VENUE_REQUIRED"),
        ("check", 400, "SHOW_INVALID"),
    ],
)
async def test_an_untranslated_constraint_becomes_an_entity_error(
    build_app: BuildApp, kind: str, status: int, code: str
) -> None:
    async with build_app() as (_, client):
        response = await client.get(f"/api/_test/sql/{kind}")

    body = assert_error(response, status, code)
    if kind == "notnull":
        assert body["errors"] == [{"field": "name", "error": "is required"}]


@pytest.mark.parametrize("path", ["/api/_test/deadlock", "/api/_test/serialization"])
async def test_a_deadlock_or_serialization_failure_answers_503_service_busy(
    build_app: BuildApp, path: str
) -> None:
    async with build_app() as (_, client):
        response = await client.get(path)

    assert_error(response, 503, "SERVICE_BUSY")
    assert response.headers["retry-after"] == "5"


async def test_a_statement_timeout_answers_503_service_busy(build_app: BuildApp) -> None:
    async with build_app(db={"statement_timeout_ms": 300}) as (_, client):
        response = await client.get("/api/_test/sql/slow")

    assert_error(response, 503, "SERVICE_BUSY")
    assert response.headers["retry-after"] == "5"


async def test_too_many_connections_for_the_role_answers_503_service_busy(
    build_app: BuildApp, worker_id: str
) -> None:
    settings = make_settings(worker_id)
    master = create_async_engine(
        settings.db.url("master", driver="asyncpg").set(database="postgres")
    )

    async def set_limit(value: int) -> None:
        async with master.connect() as connection:
            await connection.execution_options(isolation_level="AUTOCOMMIT")
            await connection.exec_driver_sql(f"ALTER ROLE concert_app CONNECTION LIMIT {value}")

    async with build_app() as (app, client):
        await set_limit(0)  # start-up already connected; the next new connection is refused
        try:
            await app.state.engine.dispose()
            response = await client.get("/api/_test/sql/ok")
        finally:
            await set_limit(-1)
            await master.dispose()

    assert_error(response, 503, "SERVICE_BUSY")
    assert response.headers["retry-after"] == "5"


async def test_an_unreachable_database_answers_503_with_retry_after_30_and_health_503(
    build_app: BuildApp, worker_id: str, dead_port: int
) -> None:
    async with build_app() as (app, client):
        dead = make_settings(worker_id, db={"host": "127.0.0.1", "port": dead_port})
        from src.core import database

        await app.state.engine.dispose()
        app.state.engine = database.create_engine(dead)
        with capture_logs() as logs:
            api = await client.get("/api/_test/sql/ok")
            health = await client.get("/api/health")

    assert_error(api, 503, "SERVICE_UNAVAILABLE")
    assert api.headers["retry-after"] == "30"
    assert health.status_code == 503
    assert health.json()["status"] == "down"
    assert health.json()["checks"]["database"]["failure"] == "unreachable"
    assert [line["log_level"] for line in logs if line["event"] == "database unavailable"] == [
        "warning"
    ]


async def test_a_database_error_that_is_not_translated_is_a_bug_500(build_app: BuildApp) -> None:
    async with build_app() as (_, client):
        response = await client.get("/api/_test/sql/syntax")

    assert_error(response, 500, "INTERNAL_SERVER_ERROR")
    assert "SELEC" not in response.text


def test_app_fixture_type_is_used(app: FastAPI) -> None:  # keeps the import honest
    assert isinstance(app, FastAPI)


_ = httpx
