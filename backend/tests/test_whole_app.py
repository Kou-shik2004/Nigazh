"""Rules over every route, read from the app's own route list: a new route that breaks one fails
here
without a new test (standard 10, tests over the whole app)."""

import re
from typing import Any

import httpx
from fastapi import FastAPI
from structlog.testing import capture_logs

from tests.assertions import assert_error
from tests.conftest import BuildApp
from tests.support import fill, route_table

# Routes outside `/api/v1`: the system routes and the webhooks, whose URLs are typed into other
# services'
# dashboards and so must not move with a version (low-level 2).
OUTSIDE_V1 = {"/api/health", "/api/docs", "/api/openapi.json", "/api/{path:path}"}
OUTSIDE_V1_PREFIXES = ("/api/webhooks/",)

# Every route that writes. A later ticket that adds one adds it here AND its protected-field test
# (C3: a client
# cannot set a field the server owns). Empty in ticket 01: it has no write route.
WRITE_ROUTES: list[tuple[str, str]] = []

API_METHODS = ["GET", "POST", "PUT", "PATCH", "DELETE"]


def api_routes(app: FastAPI) -> list[dict[str, Any]]:
    return [r for r in route_table(app) if r["path"].startswith("/api")]


# --- Every API route answers JSON for an unknown path below it ---


async def test_every_api_route_answers_json_for_an_unknown_path_below_it(
    build_app: BuildApp,
) -> None:
    async with build_app() as (app, client):
        paths = {fill(r["path"]) for r in api_routes(app) if r["path"] != "/api/{path:path}"}
        assert paths, "no routes were found"
        for path in sorted(paths):
            response = await client.get(f"{path}/nothing-here")
            assert_error(response, 404, "NOT_FOUND")


# --- Tags, names, operation IDs ---


async def test_every_route_has_a_tag_and_a_unique_name(build_app: BuildApp) -> None:
    async with build_app() as (_, client):
        document = (await client.get("/api/openapi.json")).json()

    operation_ids = []
    for path, operations in document["paths"].items():
        for method, operation in operations.items():
            assert operation["tags"], f"{method.upper()} {path} has no tag"
            operation_ids.append(operation["operationId"])
    assert len(operation_ids) == len(set(operation_ids)), "two routes share an operation ID"


async def test_operation_ids_are_the_tag_and_the_function_name(
    app: FastAPI, client: httpx.AsyncClient
) -> None:
    document = (await client.get("/api/openapi.json")).json()

    assert document["paths"]["/api/health"]["get"]["operationId"] == "system-get_health"


# --- The documented error shape: 400 everywhere, never 422 ---


async def test_every_route_documents_the_400_shape_and_none_documents_422(
    build_app: BuildApp,
) -> None:
    async with build_app() as (_, client):
        document = (await client.get("/api/openapi.json")).json()

    assert document["paths"], "no documented routes"
    for path, operations in document["paths"].items():
        for method, operation in operations.items():
            responses = operation["responses"]
            assert "422" not in responses, f"{method.upper()} {path} documents 422"
            ref = responses["400"]["content"]["application/json"]["schema"]["$ref"]
            assert ref == "#/components/schemas/ErrorResponse", f"{method.upper()} {path}"
    schemas = document["components"]["schemas"]
    assert "HTTPValidationError" not in schemas
    assert "ValidationError" not in schemas
    assert set(schemas["ErrorResponse"]["required"]) == {
        "code", "message", "status", "override", "errors", "action",
    }  # fmt: skip


# --- Route order ---


def _could_match(parameter_route: dict[str, Any], static_path: str) -> bool:
    pattern = re.sub(
        r"\{[^}:]+(:path)?\}", lambda m: ".+" if m.group(1) else "[^/]+", parameter_route["path"]
    )
    return re.fullmatch(pattern, static_path) is not None


async def test_every_static_route_a_parameter_route_could_match_is_called(
    build_app: BuildApp,
) -> None:
    async with build_app() as (app, client):
        routes = api_routes(app)
        # The catch-all is declared last on purpose, and Starlette's own docs routes are not ours to
        # order.
        parameter_routes = [
            r for r in routes if "{" in r["path"] and r["path"] != "/api/{path:path}"
        ]
        static_routes = [
            r
            for r in routes
            if "{" not in r["path"] and r["methods"] and hasattr(r["original"], "dependant")
        ]
        clashing = [
            r for r in static_routes if any(_could_match(p, r["path"]) for p in parameter_routes)
        ]
        for route in clashing:
            with capture_logs() as logs:
                for method in route["methods"]:
                    await client.request(method, route["path"])
            answered = {line["route"] for line in logs if line["event"] == "access"}
            assert answered == {route["path"]}, f"{route['path']} was answered by {answered}"


async def test_the_catch_all_is_declared_after_every_other_route(build_app: BuildApp) -> None:
    async with build_app() as (application, _):
        paths = [r["path"] for r in route_table(application)]

    assert paths[-1] == "/api/{path:path}"
    assert paths.count("/api/{path:path}") == 1


# --- The version prefix and write routes ---


def test_every_route_is_under_api_v1_except_the_system_routes_and_webhooks(app: FastAPI) -> None:
    for route in api_routes(app):
        path = route["path"]
        outside = path in OUTSIDE_V1 or path.startswith(OUTSIDE_V1_PREFIXES)
        assert outside or path.startswith("/api/v1/"), (
            f"{path} is neither under /api/v1 nor a system route"
        )


def test_the_list_of_write_routes_is_the_one_each_ticket_keeps(app: FastAPI) -> None:
    writes = sorted(
        (method, route["path"])
        for route in api_routes(app)
        for method in route["methods"]
        if method in {"POST", "PUT", "PATCH", "DELETE"} and route["path"] != "/api/{path:path}"
    )

    assert writes == sorted(WRITE_ROUTES)


# --- No CORS: one origin (D18, C5) ---


async def test_no_route_answers_with_a_cors_header_to_a_foreign_origin_or_a_preflight(
    build_app: BuildApp,
) -> None:
    async with build_app() as (app, client):
        paths = sorted({fill(r["path"]) for r in api_routes(app)})
        assert paths
        for path in paths:
            for method in API_METHODS:
                answer = await client.request(
                    method, path, headers={"Origin": "https://evil.example"}
                )
                preflight = await client.options(
                    path,
                    headers={
                        "Origin": "https://evil.example",
                        "Access-Control-Request-Method": "POST",
                        "Access-Control-Request-Headers": "authorization",
                    },
                )
                for response in (answer, preflight):
                    cors = [
                        name
                        for name in response.headers
                        if name.lower().startswith("access-control-")
                    ]
                    assert cors == [], f"{method} {path}: {cors}"
