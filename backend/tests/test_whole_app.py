"""Rules over every route, read from the app's route list (low-level 8, Tests over the whole app).

Each rule is a function that returns the routes breaking it. It runs over the real app, so a later
route that breaks a rule fails here without a new test; and over a router built to break it, so the
check is shown to fail.
"""

import re
import time
from collections import Counter
from typing import Annotated, Any
from uuid import UUID

import pytest
from fastapi import APIRouter, Depends, FastAPI, Request
from fastapi.dependencies.models import Dependant
from fastapi.responses import HTMLResponse
from fastapi.routing import iter_route_contexts
from pydantic import BaseModel
from sqlalchemy import text
from starlette.routing import Match

from src import main
from src.accounts import models as accounts_models
from src.accounts import router as accounts_router
from src.accounts import service as accounts_service
from src.core import database, middleware
from src.shows import router as shows_router
from tests.auth import clerk_refuses_every_call, signed_in
from tests.support import (
    WORKER,
    accounts_settings,
    connect_as_migrator,
    make_settings,
    serving,
    store_client,
)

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


def reaches_another_route(app: FastAPI, path: str, own: str) -> bool:
    """Whether a route other than `own` and the catch-all takes this path: `/venues/{venueId}`
    takes `/venues/no-such-path`, so below `/venues` that path is not unknown, and its answer is
    that route's. `own` stays checked: a route that swallows the paths below it is what is
    caught."""
    scope = {"type": "http", "method": "GET", "path": path, "root_path": ""}
    return any(
        route.matches(scope)[0] is Match.FULL
        for route in iter_route_contexts(app.router.routes)
        if route.path not in {own, "/api/{path:path}"}
    )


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
            if reaches_another_route(app, below, path):
                continue
            response = await http.get(below)
            body = response.json() if response.headers["content-type"] == "application/json" else {}
            if response.status_code != 404 or body.get("code") != "NOT_FOUND":
                problems.append(
                    f"GET {below}: {response.status_code} {response.headers['content-type']}"
                )
    return problems


# The only routes open without a permission (3.22, 3.23): health, the docs, the two webhooks (each
# one's signature is its authentication, 08-03 and 09-05) and the catch-all, which answers 404 or
# 405 for anything else.
PUBLIC = {
    "/api/health",
    "/api/docs",
    "/api/openapi.json",
    "/api/webhooks/auth-provider",
    "/api/webhooks/payment-gateway",
    "/api/{path:path}",
}


def _declares_permission(dependant: Dependant) -> bool:
    return any(
        isinstance(sub.call, accounts_router.RequirePermission) or _declares_permission(sub)
        for sub in dependant.dependencies
    )


def routes_without_permission(app: FastAPI) -> list[str]:
    """Deny by default (3.23): every route declares `require_permission`, unless it is public."""
    problems = []
    for route in iter_route_contexts(app.router.routes):
        path = route.path or ""
        if path in PUBLIC:
            continue
        dependant = getattr(route, "dependant", None)
        if dependant is None or not _declares_permission(dependant):
            problems.append(f"{','.join(sorted(route.methods or []))} {path}")
    return problems


def _calls_of(dependant: Dependant, kind: type) -> list[Any]:
    """Every dependency of this class under a route, router-level ones included."""
    found = []
    for sub in dependant.dependencies:
        if isinstance(sub.call, kind):
            found.append(sub.call)
        found += _calls_of(sub, kind)
    return found


def route_limit_groups(app: FastAPI) -> dict[str, str]:
    """The group each route counts in, by `METHOD path`; a route with no group is left out."""
    groups = {}
    for route in iter_route_contexts(app.router.routes):
        dependant = getattr(route, "dependant", None)
        calls = [] if dependant is None else _calls_of(dependant, accounts_router.CheckLimit)
        for call in calls:
            by_text = call.group is shows_router.search_or_browse
            name = "by text" if by_text else call.group.value
            groups[f"{','.join(sorted(route.methods or []))} {route.path}"] = name
    return groups


def routes_without_a_limit(app: FastAPI) -> list[str]:
    """Every route is in one limit group (3.9), unless it is public or exempt from the limits."""
    problems = []
    for route in iter_route_contexts(app.router.routes):
        path = route.path or ""
        if path in PUBLIC | middleware.LIMIT_EXEMPT_PATHS:
            continue
        dependant = getattr(route, "dependant", None)
        calls = [] if dependant is None else _calls_of(dependant, accounts_router.CheckLimit)
        if len(calls) != 1:
            problems.append(f"{','.join(sorted(route.methods or []))} {path}: {len(calls)} groups")
    return problems


# The routes signed in by Clerk's cookie instead of the Bearer header (3.22): the live streams.
COOKIE_PATHS = {
    "/api/v1/shows/{showId}/seat-map/stream",
    "/api/v1/organizer/shows/{showId}/sales/stream",
    "/api/v1/shows/{showId}/queue-entries/me/stream",
}


def operations_without_bearer(app: FastAPI) -> list[str]:
    """Every API operation shows its sign-in in the docs: Bearer, and on the live streams the
    cookie (low-level 2, API docs)."""
    return [
        f"{method} {path}"
        for method, path, operation in operations(app)
        if path.startswith("/api/v1/")
        and operation.get("security")
        != [{"ClerkSessionCookie" if path in COOKIE_PATHS else "ClerkSession": []}]
    ]


async def stored_state() -> tuple[list[Any], list[Any]]:
    """Every row of every table, and every key of this worker's kept-store database.

    Not the cache store: a GET that fills a cache copy (B5, 3.16) changes no state. Not the
    `ratelimit:` keys either: every request, a GET too, is counted (3.9), and a count is not state a
    forged GET could use, which is what D19's "no CSRF token" rests on.
    """
    conn = await connect_as_migrator()
    try:
        tables = await conn.fetch(
            "SELECT quote_ident(tablename) AS name FROM pg_tables "
            "WHERE schemaname = 'public' AND tablename <> 'alembic_version' ORDER BY tablename"
        )
        rows = [
            (
                table["name"],
                sorted(str(tuple(row)) for row in await conn.fetch(f"TABLE {table['name']}")),
            )
            for table in tables
        ]
    finally:
        await conn.close()
    store = store_client("kept")
    try:
        counts = set(await store.keys("ratelimit:*"))
        keys = sorted(
            [(key, await store.dump(key)) for key in await store.keys("*") if key not in counts]
        )
    finally:
        await store.aclose()
    return rows, keys


async def gets_that_change_state(app: FastAPI) -> list[str]:
    """No GET changes state (3.24 D19: no CSRF token because of it). Each GET is called as each
    role; the accounts are made before, since a first sign-in's row is the auth step's (02-02)."""
    gets = sorted(
        {
            route.path or ""
            for route in iter_route_contexts(app.router.routes)
            if "GET" in (route.methods or set()) and (route.path or "").startswith("/api/")
        }
    )
    problems = []
    async with serving(app) as http:
        callers = [await signed_in(role.value) for role in accounts_models.Role]
        for path in gets:
            for _, headers in callers:
                before = await stored_state()
                with clerk_refuses_every_call():
                    await http.get(filled(path), headers=headers)
                if await stored_state() != before:
                    problems.append(f"GET {path}")
                    break
    return problems


async def routes_the_ip_limits_miss(app: FastAPI) -> list[str]:
    """Every route is counted by the IP limits except the allow-list (3.9; low-level 8).

    The ceiling is one and each route is called from its own address, so a second call is refused
    exactly when the route is counted. Every route, the docs and the catch-all included, in every
    method it takes; a route on the allow-list must never be refused.
    """
    cookie = accounts_service.DeviceCookies(accounts_settings())
    headers_of = {"Cookie": f"__Host-device={cookie.value_for(UUID(int=1), int(time.time()))}"}
    calls = sorted(
        {
            (method, route.path or "")
            for route in iter_route_contexts(app.router.routes)
            for method in route.methods or set()
        }
    )
    problems = []
    async with serving(app) as http:
        for index, (method, path) in enumerate(calls):
            address = f"10.{index // 200}.{index % 200}.1:4711"
            headers = headers_of | {"CloudFront-Viewer-Address": address}
            answers = [await http.request(method, filled(path), headers=headers) for _ in range(2)]
            counted = answers[1].status_code == 429
            if counted == (path in middleware.LIMIT_EXEMPT_PATHS):
                problems.append(f"{method} {path}: {'not ' if not counted else ''}counted")
    return problems


# The real app


def test_every_route_documents_the_400_and_never_422() -> None:
    app = real_app()

    # The health route (01-10) is documented: the check has something to walk.
    assert ("GET", "/api/health") in [(method, path) for method, path, _ in operations(app)]
    assert undocumented_400s(app) == []


def test_every_route_declares_a_permission_unless_it_is_public() -> None:
    app = real_app()

    # `GET /me` is checked, so the walk reaches the API's routes.
    assert "/api/v1/me" in {route.path for route in iter_route_contexts(app.router.routes)}
    assert routes_without_permission(app) == []


def test_every_api_operation_shows_bearer_security() -> None:
    document = real_app().openapi()

    assert document["components"]["securitySchemes"] == {
        "ClerkSession": {
            "type": "http",
            "scheme": "bearer",
            "description": "Clerk's session token",
        },
        # The live streams' (11-01): the browser's `EventSource` sends only cookies.
        "ClerkSessionCookie": {
            "type": "apiKey",
            "in": "cookie",
            "name": "__session",
            "description": "Clerk's session token, in its cookie (the live streams only)",
        },
        # The Clerk webhook shows its signature as its security (low-level 2, API docs; 08-03).
        "SvixSignature": {
            "type": "apiKey",
            "in": "header",
            "name": "svix-signature",
            "description": (
                "Svix's signature over the raw body (`svix-id`, `svix-timestamp`, 5-minute window)"
            ),
        },
        # And Razorpay's (09-05).
        "RazorpaySignature": {
            "type": "apiKey",
            "in": "header",
            "name": "X-Razorpay-Signature",
            "description": "HMAC-SHA256 of the raw body with the webhook secret, lowercase hex",
        },
    }
    webhook = document["paths"]["/api/webhooks/auth-provider"]["post"]
    assert webhook["security"] == [{"SvixSignature": []}]
    # (The app-wide 429 is on every route, the health route too, although neither is limited.)
    assert set(webhook["responses"]) >= {"200", "400", "503"}
    payment_webhook = document["paths"]["/api/webhooks/payment-gateway"]["post"]
    assert payment_webhook["security"] == [{"RazorpaySignature": []}]
    assert set(payment_webhook["responses"]) >= {"200", "400", "503"}
    assert ("GET", "/api/v1/me") in [(m, p) for m, p, _ in operations(real_app())]
    assert operations_without_bearer(real_app()) == []
    # An error of a stream route is JSON, not an event stream.
    for path in sorted(COOKIE_PATHS):
        stream = document["paths"][path]["get"]["responses"]
        assert list(stream["200"]["content"]) == ["text/event-stream"], path
        for status in ("400", "401", "403", "404", "429", "503"):
            assert list(stream[status]["content"]) == ["application/json"], (path, status)


async def test_every_route_is_counted_by_the_ip_limits_except_health_and_the_webhooks() -> None:
    app = main.create_app(
        make_settings(**SETTINGS, ip_limit_per_minute=1, client_ip_source="cloudfront")
    )

    # The docs and the catch-all are routes too, so the walk reaches unknown paths.
    assert "/api/{path:path}" in {route.path for route in iter_route_contexts(app.router.routes)}
    assert await routes_the_ip_limits_miss(app) == []


def test_the_routes_the_ip_limits_leave_out_are_the_ones_the_design_names() -> None:
    # 3.9 (Koushik, 19 Nov): the health route and the two webhooks, nothing else.
    assert {
        "/api/health",
        "/api/webhooks/payment-gateway",
        "/api/webhooks/auth-provider",
    } == middleware.LIMIT_EXEMPT_PATHS


def test_every_route_is_in_one_limit_group_unless_it_is_public() -> None:
    app = real_app()

    # `GET /me` is checked, so the walk reaches the API's routes.
    assert "GET /api/v1/me" in route_limit_groups(app)
    assert routes_without_a_limit(app) == []


def test_each_route_counts_in_the_group_the_design_names() -> None:
    # 3.9: browse, search and the full seat map read; the Organizer and Admin routes in Browse,
    # `GET /shows` by its text; reserving Seats (05-04) in its own group.
    assert route_limit_groups(real_app()) == {
        "GET /api/v1/me": "browse",
        # V1.1 03: asking for one's own deletion has its own group (3.9).
        "POST /api/v1/me/deletion": "account_deletion",
        "GET /api/v1/organizer/profile": "browse",
        "PUT /api/v1/organizer/profile": "browse",
        "GET /api/v1/admin/organizer-profiles": "browse",
        "POST /api/v1/admin/organizer-profiles/{profileId}/approval": "browse",
        "POST /api/v1/admin/organizer-profiles/{profileId}/rejection": "browse",
        "GET /api/v1/admin/accounts": "browse",
        "PUT /api/v1/admin/accounts/{accountId}/suspension": "browse",
        "DELETE /api/v1/admin/accounts/{accountId}/suspension": "browse",
        "GET /api/v1/admin/actions": "browse",
        "GET /api/v1/admin/shows": "browse",
        "GET /api/v1/admin/shows/{showId}": "browse",
        "PATCH /api/v1/admin/shows/{showId}": "browse",
        "PUT /api/v1/admin/shows/{showId}/poster": "browse",
        "POST /api/v1/admin/shows/{showId}/cancellation": "browse",
        "GET /api/v1/venues": "browse",
        "GET /api/v1/venues/{venueId}": "browse",
        "GET /api/v1/shows": "by text",
        "GET /api/v1/shows/{showId}": "browse",
        "POST /api/v1/organizer/shows": "browse",
        "GET /api/v1/organizer/shows": "browse",
        "GET /api/v1/organizer/shows/{showId}": "browse",
        "PATCH /api/v1/organizer/shows/{showId}": "browse",
        "POST /api/v1/organizer/shows/{showId}/cancellation": "browse",
        "PUT /api/v1/organizer/shows/{showId}/poster": "browse",
        "PUT /api/v1/shows/{showId}/reservation": "reserve",
        # 12-03: joining a queue has its own group (3.9).
        "POST /api/v1/shows/{showId}/queue-entries": "queue_join",
        # 05-06: reading and releasing one's own Reservation count in Browse (3.9), and the seat
        # map moved to the reservations area (low-level 4) with its own group.
        "GET /api/v1/shows/{showId}/reservation": "browse",
        "DELETE /api/v1/shows/{showId}/reservation": "browse",
        "GET /api/v1/shows/{showId}/seat-map": "seat_map",
        # 11-01: a stream is opened once per page, so its opens count in Browse (3.9).
        "GET /api/v1/shows/{showId}/seat-map/stream": "browse",
        "GET /api/v1/shows/{showId}/queue-entries/me/stream": "browse",
        # 11-04: the Organizer's sales read and stream opens count in Browse (3.9).
        "GET /api/v1/organizer/shows/{showId}/sales": "browse",
        "GET /api/v1/organizer/shows/{showId}/sales/stream": "browse",
        # 11-05: the Buyer list and its CSV count in Browse too (3.9).
        "GET /api/v1/organizer/shows/{showId}/buyers": "browse",
        # 09-02: starting a payment has its own group (3.9).
        "POST /api/v1/payments": "start_payment",
        # 09-04: the payment's read and the checkout result count in Browse (3.9, the line under
        # the table).
        "GET /api/v1/payments/{paymentId}": "browse",
        "PUT /api/v1/payments/{paymentId}/checkout-result": "browse",
        # 13-04: the Admin's failed-refunds list and retry count in Browse, as the Admin's others.
        "GET /api/v1/admin/failed-refunds": "browse",
        "POST /api/v1/admin/payments/{paymentId}/refund-retries": "browse",
        # 09-07: "My tickets" and the Booking page are reads a person clicks (3.9).
        "GET /api/v1/bookings": "browse",
        "GET /api/v1/bookings/{bookingId}": "browse",
        # 13-06: the Buyer's cancel and refund request are clicks on "My tickets" (3.9).
        "POST /api/v1/bookings/{bookingId}/cancellation": "browse",
        "POST /api/v1/bookings/{bookingId}/refund-requests": "browse",
        # 09-08: a ticket download is a read a person clicks (3.9).
        "GET /api/v1/tickets/{ticketId}/pdf": "browse",
    }


async def test_no_get_route_changes_state() -> None:
    assert await gets_that_change_state(real_app()) == []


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
        "accounts-request_deletion",
        "organizers-read_profile",
        "organizers-apply",
        "admin-organizers-list_profiles",
        "admin-organizers-approve",
        "admin-organizers-reject",
        "admin-accounts-list_accounts",
        "admin-accounts-suspend_account",
        "admin-accounts-lift_suspension",
        "admin-list_actions",
        "venues-list_venues",
        "venues-read_venue",
        "shows-browse_shows",
        "shows-read_show",
        "organizer-shows-create_show",
        "organizer-shows-list_own_shows",
        "organizer-shows-read_own_show",
        "organizer-shows-update_own_show",
        "organizer-shows-replace_show_poster",
        "organizer-shows-cancel_own_show",
        "admin-shows-list_any_shows",
        "admin-shows-read_any_show",
        "admin-shows-update_any_show",
        "admin-shows-replace_any_show_poster",
        "admin-shows-cancel_any_show",
        "reservations-reserve_seats",
        "reservations-read_reservation",
        "reservations-release_reservation",
        "reservations-read_seat_map",
        "reservations-stream_seat_map",
        "queue-join_queue",
        "queue-stream_place",
        "payments-start_payment",
        "payments-read_payment",
        "payments-take_checkout_result",
        "admin-payments-list_failed_refunds",
        "admin-payments-retry_refund",
        "bookings-list_bookings",
        "bookings-read_booking",
        "bookings-cancel_booking",
        "bookings-request_refund",
        "bookings-download_ticket",
        "organizer-sales-read_sales",
        "organizer-sales-list_buyers",
        "organizer-sales-stream_sales",
        "things-list_things",
        "system-read_health",
        "webhooks-receive_clerk_event",
        "webhooks-receive_razorpay_event",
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


def test_the_permission_walk_catches_a_route_without_one() -> None:
    bad = APIRouter(tags=["things"])

    @bad.get("/things")
    async def list_things() -> None:
        pass

    # Signed in but no permission: still refused by the walk.
    @bad.get("/signed-in-only")
    async def read_signed_in(_account: accounts_router.CurrentAccount) -> None:
        pass

    app = main.create_app(make_settings(), [bad])

    assert routes_without_permission(app) == ["GET /api/v1/things", "GET /api/v1/signed-in-only"]


def test_the_limit_walk_catches_a_route_with_a_permission_and_no_group() -> None:
    bad = APIRouter(tags=["things"])
    reader = Depends(
        accounts_router.require_permission(accounts_models.Permission.ACCOUNT_READ_OWN)
    )

    @bad.get("/things")
    async def list_things(_account: Annotated[accounts_models.Account, reader]) -> None:
        pass

    app = main.create_app(make_settings(), [bad])

    assert routes_without_a_limit(app) == ["GET /api/v1/things: 0 groups"]


def test_the_bearer_check_catches_an_operation_with_no_token() -> None:
    app = main.create_app(make_settings(), [things_router("/things")])

    assert operations_without_bearer(app) == ["GET /api/v1/things"]


async def test_the_get_check_catches_a_get_that_writes() -> None:
    bad = APIRouter(tags=["things"])
    reader = Depends(
        accounts_router.require_permission(accounts_models.Permission.ACCOUNT_READ_OWN)
    )

    @bad.get("/visits")
    async def count_visit(
        _account: Annotated[accounts_models.Account, reader], engine: database.Engine
    ) -> None:
        async with engine.begin() as conn:
            await conn.execute(text("UPDATE account SET name = 'visited'"))

    app = main.create_app(make_settings(), [bad])

    assert await gets_that_change_state(app) == ["GET /api/v1/visits"]


async def test_the_get_check_catches_a_get_that_writes_to_the_store() -> None:
    bad = APIRouter(tags=["things"])
    reader = Depends(
        accounts_router.require_permission(accounts_models.Permission.ACCOUNT_READ_OWN)
    )

    @bad.get("/hits")
    async def count_hit(
        _account: Annotated[accounts_models.Account, reader], request: Request
    ) -> None:
        await request.app.state.store.incr(f"hits:{WORKER}")

    app = main.create_app(make_settings(), [bad])

    assert await gets_that_change_state(app) == ["GET /api/v1/hits"]
