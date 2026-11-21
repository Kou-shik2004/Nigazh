"""Rules over every route, read from the app's route list (low-level 8, Tests over the whole app).

Each rule is a function that returns the routes breaking it. It runs over the real app, so a later
route that breaks a rule fails here without a new test; and over a router built to break it, so the
check is shown to fail.
"""

import re
from collections import Counter
from typing import Any

import pytest
from fastapi import APIRouter, FastAPI
from fastapi.responses import HTMLResponse
from fastapi.routing import iter_route_contexts
from pydantic import BaseModel
from starlette.routing import Match

from src import main
from tests.support import make_settings, serving

# The docs routes are on, so the walk covers them too.
SETTINGS = {"docs_enabled": True}


def real_app() -> FastAPI:
    return main.create_app(make_settings(**SETTINGS))


def operations(app: FastAPI) -> list[tuple[str, str, dict[str, Any]]]:
    return [
        (method.upper(), path, operation)
        for path, item in app.openapi()["paths"].items()
        for method, operation in item.items()
    ]


def undocumented_400s(app: FastAPI) -> list[str]:
    """Every operation documents the 400 `ErrorBody` and never FastAPI's 422 (`fastapi/api.md`)."""
    problems = []
    for method, path, operation in operations(app):
        responses = operation["responses"]
        schema = (
            responses.get("400", {}).get("content", {}).get("application/json", {}).get("schema")
        )
        if schema != {"$ref": "#/components/schemas/ErrorBody"}:
            problems.append(f"{method} {path}: no 400 ErrorBody")
        if "422" in responses:
            problems.append(f"{method} {path}: documents 422")
    return problems


def unstable_operation_ids(app: FastAPI) -> list[str]:
    """Every operation has a tag and an operation ID no other operation has (`fastapi/api.md`)."""
    problems = [
        f"{method} {path}: no tag" for method, path, op in operations(app) if not op["tags"]
    ]
    counts = Counter(operation["operationId"] for _, _, operation in operations(app))
    problems += [f"{name}: used {count} times" for name, count in counts.items() if count > 1]
    return problems


def shadowed_static_routes(app: FastAPI) -> list[str]:
    """Each static route is the one the router picks for its own path (standard 03, Route order).

    The router takes the first route that fully matches, so a parameter route declared before a
    static one (or a static route declared after the catch-all) takes its requests (D2).
    """
    # In the router's order, with each included router's routes in its place.
    routes = list(iter_route_contexts(app.router.routes))
    problems = []
    for route in routes:
        if route.param_convertors:
            continue
        for method in sorted(route.methods or []):
            scope = {"type": "http", "path": route.path, "method": method, "root_path": ""}
            first = next(item for item in routes if item.matches(scope)[0] is Match.FULL)
            if first.path != route.path:
                problems.append(f"{method} {route.path} goes to {first.path}")
    return problems


def filled(path: str) -> str:
    """A route path with a value in every parameter."""
    return re.sub(r"\{[^}]+\}", "1", path)


async def non_json_below_api_routes(app: FastAPI) -> list[str]:
    """An unknown path below every API route answers the JSON 404 (the catch-all, D2)."""
    # A route context's path is typed optional: only a route kind with no path has none.
    paths = {
        path
        for route in iter_route_contexts(app.router.routes)
        if (path := route.path or "").startswith("/api/") and path != "/api/{path:path}"
    }
    problems = []
    async with serving(app) as http:
        for path in sorted(paths):
            below = f"{filled(path)}/no-such-path"
            response = await http.get(below)
            body = response.json() if response.headers["content-type"] == "application/json" else {}
            if response.status_code != 404 or body.get("code") != "NOT_FOUND":
                problems.append(
                    f"GET {below}: {response.status_code} {response.headers['content-type']}"
                )
    return problems


# The real app


def test_every_route_documents_the_400_and_never_422() -> None:
    app = real_app()

    # The health route (01-10) is documented: the check has something to walk.
    assert ("GET", "/api/health") in [(method, path) for method, path, _ in operations(app)]
    assert undocumented_400s(app) == []


def test_every_route_has_a_tag_and_a_unique_operation_id() -> None:
    assert unstable_operation_ids(real_app()) == []


def test_every_static_route_is_the_one_its_path_reaches() -> None:
    app = real_app()

    # The docs routes are static and the catch-all could match them: there is something to check.
    assert "/api/docs" in {route.path for route in iter_route_contexts(app.router.routes)}
    assert shadowed_static_routes(app) == []


async def test_every_api_route_answers_json_for_an_unknown_path_below_it() -> None:
    assert await non_json_below_api_routes(real_app()) == []


# Each check catches the route that breaks its rule


class Other(BaseModel):
    reason: str


def test_the_400_check_catches_a_route_that_documents_another_400() -> None:
    bad = APIRouter(tags=["things"])

    @bad.get("/things", responses={400: {"model": Other}})
    async def list_things() -> None:
        pass

    app = main.create_app(make_settings(), [bad])

    assert undocumented_400s(app) == ["GET /api/v1/things: no 400 ErrorBody"]


def test_a_route_without_a_tag_is_refused_when_its_operation_id_is_made() -> None:
    bad = APIRouter()

    @bad.get("/things")
    async def list_things() -> None:
        pass

    app = main.create_app(make_settings(), [bad])

    with pytest.raises(TypeError, match=r"^/api/v1/things: every route needs a tag"):
        unstable_operation_ids(app)


def things_router(path: str) -> APIRouter:
    router = APIRouter(tags=["things"])

    @router.get(path)
    async def list_things() -> None:
        pass

    return router


@pytest.mark.filterwarnings("ignore:Duplicate Operation ID")
def test_the_operation_id_check_catches_two_routes_with_one_name() -> None:
    app = main.create_app(make_settings(), [things_router("/things"), things_router("/more")])

    assert unstable_operation_ids(app) == ["things-list_things: used 2 times"]


def test_operation_ids_are_the_tag_and_the_function_name() -> None:
    app = main.create_app(make_settings(), [things_router("/things")])

    # The API's own routes first (02-02), then the routers passed in, then the system routes.
    assert [operation["operationId"] for _, _, operation in operations(app)] == [
        "accounts-read_me",
        "things-list_things",
        "system-read_health",
    ]


def test_the_order_check_catches_a_parameter_route_before_a_static_one() -> None:
    bad = APIRouter(tags=["things"])

    @bad.get("/things/{thingId}")
    async def read_thing(thingId: str) -> None:
        pass

    @bad.get("/things/me")
    async def read_my_thing() -> None:
        pass

    app = main.create_app(make_settings(), [bad])

    assert shadowed_static_routes(app) == ["GET /api/v1/things/me goes to /api/v1/things/{thingId}"]


def test_the_order_check_catches_a_route_added_after_the_catch_all() -> None:
    late = APIRouter(tags=["things"])

    @late.get("/api/v1/late")
    async def late_route() -> None:
        pass

    app = main.create_app(make_settings())
    app.include_router(late)

    assert shadowed_static_routes(app) == ["GET /api/v1/late goes to /api/{path:path}"]


async def test_the_json_check_catches_a_route_that_answers_html_below_it() -> None:
    bad = APIRouter(tags=["files"])

    # A tier-4 route (standard 03): its parameter spans segments, so it takes every path below it.
    @bad.get("/files/{rest:path}", response_class=HTMLResponse)
    async def read_file(rest: str) -> str:
        return "<p>a page</p>"

    app = main.create_app(make_settings(), [bad])

    assert await non_json_below_api_routes(app) == [
        "GET /api/v1/files/1/no-such-path: 200 text/html; charset=utf-8"
    ]
