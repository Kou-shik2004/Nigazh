"""The system routes: health, and the catch-all for an unknown API path."""

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse
from starlette.routing import Match

from src.core import health
from src.core.config import CoreSettings
from src.core.errors import MethodNotAllowedError, NotFoundError

router = APIRouter(tags=["system"])
catch_all_router = APIRouter(tags=["system"])

CATCH_ALL_METHODS = ["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS", "HEAD"]


@router.get("/api/health", summary="Health of the app and its dependencies")
async def get_health(request: Request) -> JSONResponse:
    state = request.app.state
    if state.draining:
        # SIGTERM arrived: the load balancer stops sending traffic while open requests finish (D30).
        body = health.HealthResponse(status="draining", checks={})
        return JSONResponse(body.model_dump(mode="json", by_alias=True), status_code=503)
    settings: CoreSettings = state.settings
    result = await health.run_checks(
        engine=state.engine,
        optional={
            "store": state.store.ping,
            "broker": state.broker.ping,
            "cache": state.cache.ping,
        },
        timeout_seconds=settings.health_check_timeout_seconds,
    )
    return JSONResponse(
        result.model_dump(mode="json", by_alias=True),
        status_code=503 if result.status == "down" else 200,
    )


def _allowed_methods(request: Request) -> list[str]:
    """The methods that some other route answers for this path, asked of the router one method at a
    time."""
    allowed = []
    for method in CATCH_ALL_METHODS:
        scope = {**request.scope, "method": method}
        for route in request.app.router.routes:
            if getattr(route, "original_router", None) is catch_all_router:
                continue
            if route.matches(scope)[0] == Match.FULL:
                allowed.append(method)
                break
    return allowed


@catch_all_router.api_route(
    "/api/{path:path}",
    methods=CATCH_ALL_METHODS,
    include_in_schema=False,
    summary="Unknown API path",
)
async def unknown_api_path(request: Request) -> None:
    """Declared last. Without it an unknown API path could fall to the frontend's fallback and
    answer HTML.

    It matches every method, so a wrong method on a real route lands here too: that one is a 405.
    """
    allowed = _allowed_methods(request)
    if allowed:
        raise MethodNotAllowedError("METHOD_NOT_ALLOWED", headers={"Allow": ", ".join(allowed)})
    raise NotFoundError("NOT_FOUND")
