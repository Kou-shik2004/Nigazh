"""The one error shape, the typed errors and the handlers that answer with them (low-level 5).

Every error leaves as `ErrorBody` (D22). An area raises a typed error with its own code
(`<area>/models.py`); the handlers below turn library and database errors into the same shape.
Codes owned by later layers are added with them.
"""

from collections.abc import Mapping
from enum import StrEnum
from http import HTTPStatus
from typing import Any, ClassVar, Literal, cast

import structlog
from fastapi import APIRouter, FastAPI, Request
from fastapi.encoders import jsonable_encoder
from fastapi.exceptions import RequestValidationError
from fastapi.openapi.utils import get_openapi
from fastapi.responses import JSONResponse
from fastapi.routing import iter_route_contexts
from opentelemetry import trace
from pydantic import BaseModel, ConfigDict
from pydantic.alias_generators import to_camel
from sqlalchemy.exc import DBAPIError, NoResultFound
from sqlalchemy.exc import TimeoutError as PoolTimeoutError
from starlette.exceptions import HTTPException as StarletteHTTPException
from starlette.routing import Match

from src.core import power

log = structlog.get_logger(__name__)


class ErrorCode(StrEnum):
    """The codes core owns ("One situation, one answer", low-level 5)."""

    VALIDATION_FAILED = "VALIDATION_FAILED"
    HOST_NOT_ALLOWED = "HOST_NOT_ALLOWED"
    NOT_FOUND = "NOT_FOUND"
    # An edit sent no `If-Match` (standard 03, Concurrent edits). The stale one, 412, has each
    # resource's own code (`SHOW_CHANGED`).
    PRECONDITION_REQUIRED = "PRECONDITION_REQUIRED"
    PAYLOAD_TOO_LARGE = "PAYLOAD_TOO_LARGE"
    # A client is over a limit (3.9): the IP limits answer it before routing, `check_limit` after.
    RATE_LIMITED = "RATE_LIMITED"
    # The kept store is down or full, so Seats cannot be held (3.11, low-level 5); browsing works.
    BOOKING_PAUSED = "BOOKING_PAUSED"
    SERVICE_BUSY = "SERVICE_BUSY"
    SERVICE_UNAVAILABLE = "SERVICE_UNAVAILABLE"
    # The database sleeps on purpose and this visit woke it (the sleeping database): the waking
    # page, not "back soon".
    WAKING_UP = "WAKING_UP"
    INTERNAL_SERVER_ERROR = "INTERNAL_SERVER_ERROR"


# A busy moment (a full pool, a deadlock) passes in seconds; the design gives no value, so the
# client waits a little before trying again.
BUSY_RETRY_AFTER_SECONDS = 5
# The "back soon" page reloads after this long (3.13).
UNAVAILABLE_RETRY_AFTER_SECONDS = 30
# The waking page checks again this often (ticket 02 of the sleeping database).
WAKING_RETRY_AFTER_SECONDS = 10


class _ErrorModel(BaseModel):
    # Built in code by its Python names (`expected_seconds`) and sent by its camelCase ones; without
    # `validate_by_name` a field of two words is refused by its own constructor (found on
    # production, 14 Dec: the first `WAKING_UP` answer became a 500).
    model_config = ConfigDict(
        alias_generator=to_camel, validate_by_name=True, serialize_by_alias=True
    )


class FieldError(_ErrorModel):
    field: str
    error: str


class ErrorAction(_ErrorModel):
    type: str
    message: str
    value: str


class WakeInfo(_ErrorModel):
    """Where the wake is: a start under way, or a stop that must end first; and the usual wait."""

    state: Literal["waking", "going_to_sleep"]
    expected_seconds: int


class ErrorBody(_ErrorModel):
    """Standard 03: `action` is left out unless the client must do something next; `wake` is
    sent only with `WAKING_UP`."""

    code: str
    message: str
    status: int
    override: bool
    errors: list[FieldError]
    action: ErrorAction | None = None
    wake: WakeInfo | None = None


class AppError(Exception):
    """A typed error: a service raises it with its code and never picks a status (low-level 5).

    The status is `status`, not `status_code`: Sentry reports any handled error with a 5xx
    `status_code`, and a 503 is an operational error kept out of Sentry (standard 07).
    """

    status: ClassVar[int] = HTTPStatus.INTERNAL_SERVER_ERROR

    def __init__(
        self,
        code: str,
        message: str,
        *,
        errors: list[FieldError] | None = None,
        override: bool = False,
        action: ErrorAction | None = None,
        wake: WakeInfo | None = None,
        headers: dict[str, str] | None = None,
    ) -> None:
        super().__init__(code)
        self.code = code
        self.message = message
        self.errors = errors or []
        self.override = override
        self.action = action
        self.wake = wake
        self.headers = headers

    def body(self) -> ErrorBody:
        return ErrorBody(
            code=self.code,
            message=self.message,
            status=self.status,
            override=self.override,
            errors=self.errors,
            action=self.action,
            wake=self.wake,
        )


class BadRequestError(AppError):
    status = HTTPStatus.BAD_REQUEST


def invalid_fields(found: list[FieldError]) -> BadRequestError:
    """A rule the schema cannot check (two fields, a file), answered as validation is."""
    return BadRequestError(ErrorCode.VALIDATION_FAILED, "Some fields are not valid", errors=found)


class ContentTooLargeError(AppError):
    """The answer Nginx and the body limit give a body that is too large (low-level 5), for a cap
    a service counts itself."""

    status = HTTPStatus.CONTENT_TOO_LARGE

    def __init__(self) -> None:
        super().__init__(ErrorCode.PAYLOAD_TOO_LARGE, HTTPStatus.CONTENT_TOO_LARGE.phrase)


class UnauthorizedError(AppError):
    """Always with `WWW-Authenticate: Bearer` (standard 03, Status codes)."""

    status = HTTPStatus.UNAUTHORIZED

    def __init__(self, code: str, message: str) -> None:
        super().__init__(code, message, headers={"WWW-Authenticate": "Bearer"})


class ForbiddenError(AppError):
    status = HTTPStatus.FORBIDDEN


class NotFoundError(AppError):
    status = HTTPStatus.NOT_FOUND


class ConflictError(AppError):
    status = HTTPStatus.CONFLICT


class UnprocessableContentError(AppError):
    """The request is well formed but cannot be done: an idempotency key sent again with another
    body (low-level 2; the Idempotency-Key draft says 422)."""

    status = HTTPStatus.UNPROCESSABLE_CONTENT


class PreconditionFailedError(AppError):
    """The version the client edited is not the current one: reload and edit again."""

    status = HTTPStatus.PRECONDITION_FAILED


class PreconditionRequiredError(AppError):
    """An edit without `If-Match`: the client must say which version it edited."""

    status = HTTPStatus.PRECONDITION_REQUIRED


class TooManyRequestsError(AppError):
    """A route-group limit refused the request. `Retry-After` is the seconds until the next one
    passes; the IP limits' middleware sends the same body through `error_response`."""

    status = HTTPStatus.TOO_MANY_REQUESTS

    def __init__(self, retry_after_seconds: int) -> None:
        super().__init__(
            ErrorCode.RATE_LIMITED,
            "Too many requests",
            headers={"Retry-After": str(retry_after_seconds)},
        )


class ServiceUnavailableError(AppError):
    status = HTTPStatus.SERVICE_UNAVAILABLE


class ServiceBusyError(ServiceUnavailableError):
    """A busy moment that passes in seconds: a database with no free connection, or a route's
    global cap (3.9). `Retry-After` says how long to wait."""

    def __init__(self, retry_after_seconds: int) -> None:
        super().__init__(
            ErrorCode.SERVICE_BUSY,
            "We are very busy right now. Please try again in a moment.",
            headers={"Retry-After": str(retry_after_seconds)},
        )


class BookingPausedError(ServiceUnavailableError):
    """Reserving, starting a payment and joining the queue need the kept store (3.11). The page says
    booking is paused, not "back soon", because browsing still works (3.13)."""

    def __init__(self) -> None:
        super().__init__(
            ErrorCode.BOOKING_PAUSED,
            "Booking is paused for a moment. Please try again shortly.",
            # A store restart or a memory recovery is a matter of seconds, like a busy database.
            headers={"Retry-After": str(BUSY_RETRY_AFTER_SECONDS)},
        )


class WakingUpError(ServiceUnavailableError):
    """A request needed the database while it sleeps on purpose: it is waking (3.13)."""

    def __init__(self, wake: WakeInfo) -> None:
        super().__init__(
            ErrorCode.WAKING_UP,
            "The demo is waking up. This usually takes a few minutes.",
            wake=wake,
            headers={"Retry-After": str(WAKING_RETRY_AFTER_SECONDS)},
        )


def _respond(body: ErrorBody, headers: Mapping[str, str] | None = None) -> JSONResponse:
    content = body.model_dump(mode="json", exclude_none=True)
    return JSONResponse(content, status_code=body.status, headers=headers)


def render(error: AppError) -> JSONResponse:
    return _respond(error.body(), error.headers)


# Each handler below is registered for one class, so its `error` is that class (`cast`).


async def _app_error(_request: Request, error: Exception) -> JSONResponse:
    return render(cast(AppError, error))


def _field_name(location: tuple[int | str, ...]) -> str:
    # FastAPI puts where the value came from first (`body`, `query`, `path`, `header`, `cookie`);
    # the rest is the JSON name the client sent (Pydantic reports aliases).
    parts = [str(part) for part in location[1:]]
    return ".".join(parts) if parts else str(location[0])


async def _validation_error(_request: Request, error: Exception) -> JSONResponse:
    errors = []
    for item in cast(RequestValidationError, error).errors():
        if item["type"] == "json_invalid":
            # The location is a character position, not a field.
            errors.append(FieldError(field="body", error="must be valid JSON"))
        else:
            errors.append(FieldError(field=_field_name(item["loc"]), error=item["msg"]))
    return render(
        BadRequestError(ErrorCode.VALIDATION_FAILED, "Some fields are not valid", errors=errors)
    )


# Codes this API keeps although Python's names differ (3.13 renamed 413 CONTENT_TOO_LARGE).
HTTP_CODES = {HTTPStatus.REQUEST_ENTITY_TOO_LARGE: ErrorCode.PAYLOAD_TOO_LARGE}


def error_response(
    status: int, code: str, message: str, headers: Mapping[str, str] | None = None
) -> JSONResponse:
    """For middleware that answers before any handler runs (the host check, the IP limits)."""
    body = ErrorBody(code=code, message=message, status=status, override=False, errors=[])
    return _respond(body, headers)


def http_error_response(status_code: int, headers: Mapping[str, str] | None = None) -> JSONResponse:
    """An HTTP error in the shared shape; its code is the status's own name (NOT_FOUND,
    METHOD_NOT_ALLOWED) unless `HTTP_CODES` keeps another."""
    status = HTTPStatus(status_code)
    code = HTTP_CODES.get(status, status.name)
    body = ErrorBody(code=code, message=status.phrase, status=status, override=False, errors=[])
    return _respond(body, headers)


async def _http_error(_request: Request, error: Exception) -> JSONResponse:
    """Starlette's and FastAPI's own errors: the unknown path, the wrong method (with `Allow`),
    the body limit's 413 (`core/middleware.py`)."""
    http_error = cast(StarletteHTTPException, error)
    return http_error_response(http_error.status_code, http_error.headers)


# The API catch-all (low-level 3, D2): every method, so no request below /api falls through it.
catch_all = APIRouter(tags=["system"])


@catch_all.api_route(
    "/api/{path:path}",
    methods=["GET", "HEAD", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
    include_in_schema=False,
)
async def api_catch_all(request: Request) -> None:
    """Declared last: a JSON 404, or a 405 with `Allow` when another route has the path.

    Starlette's router keeps looking after a route that matches only the path, and this route
    matches every method, so the 405 Starlette would give must be found here.

    FastAPI 0.162 keeps an included router as one lazy entry; `iter_route_contexts` is how its own
    OpenAPI builder walks every route inside one. It has no docs page, so `test_errors.py` breaks if
    an update renames or changes it.
    """
    allowed: set[str] = set()
    for route in iter_route_contexts(request.app.router.routes):
        if route.matches(request.scope)[0] is Match.PARTIAL:
            allowed |= route.methods or set()
    if allowed:
        raise StarletteHTTPException(
            HTTPStatus.METHOD_NOT_ALLOWED, headers={"Allow": ", ".join(sorted(allowed))}
        )
    raise StarletteHTTPException(HTTPStatus.NOT_FOUND)


# SQLSTATEs (Postgres, Appendix A) that mean "busy", answered 503 SERVICE_BUSY (low-level 5).
BUSY = {
    "53300": "too many connections",
    "57014": "statement timeout",
    "40P01": "deadlock",
    "40001": "serialization failure",
}
# The server is going away or cannot take connections now: class 08 and these three.
GONE = {"57P01", "57P02", "57P03"}


def _sqlstate(error: DBAPIError) -> str | None:
    return getattr(error.orig, "sqlstate", None)


def _driver_error(error: DBAPIError) -> Any:
    """asyncpg's own error, which carries the constraint, table and column names."""
    return error.orig.__cause__ if error.orig is not None else None


def _constraint_error(error: DBAPIError, sqlstate: str) -> AppError | None:
    """The database's safety net of standard 07, read from the names the driver reports."""
    driver = _driver_error(error)
    table = getattr(driver, "table_name", None)
    if table is None:
        return None
    entity = table.upper()
    if sqlstate == "23505":
        return ConflictError(
            f"{entity}_ALREADY_EXISTS",
            f"A {table.replace('_', ' ')} with this value already exists",
        )
    if sqlstate == "23503":
        # `<table>_<column>_fkey` (migrations/README.md): the column names what is missing.
        column = driver.constraint_name.removeprefix(f"{table}_").removesuffix("_fkey")
        referenced = column.removesuffix("_id")
        return BadRequestError(
            f"{referenced.upper()}_NOT_FOUND",
            f"The {referenced.replace('_', ' ')} does not exist",
        )
    if sqlstate == "23502":
        return BadRequestError(
            f"{entity}_REQUIRED",
            "A required value is missing",
            errors=[FieldError(field=to_camel(driver.column_name), error="is required")],
        )
    if sqlstate == "23514":
        return BadRequestError(f"{entity}_INVALID", "A value is not allowed")
    return None


async def _unavailable(request: Request, reason: str) -> ServiceUnavailableError:
    """The database could not be reached. Asleep on purpose (RDS's own status, `core/power.py`):
    this visit wakes it and the answer is `WAKING_UP`; anything else is "back soon". An awake
    database never comes here, so the normal path makes no AWS call."""
    power_switch: power.DatabasePower | None = request.app.state.power
    if power_switch is not None and (state := await power_switch.state()) in power.SLEEPING:
        route = request.scope.get("route")
        await power_switch.wake(
            request.app.state.store,
            reason="visit",
            route=getattr(route, "path", request.url.path),
        )
        # An `asleep` database is reported as waking: the start was just asked for.
        shown: Literal["waking", "going_to_sleep"] = (
            "going_to_sleep" if state == "going_to_sleep" else "waking"
        )
        return WakingUpError(WakeInfo(state=shown, expected_seconds=power.expected_seconds(state)))
    log.warning("database_unavailable", reason=reason)
    return ServiceUnavailableError(
        ErrorCode.SERVICE_UNAVAILABLE,
        "We will be back in a few minutes",
        headers={"Retry-After": str(UNAVAILABLE_RETRY_AFTER_SECONDS)},
    )


def _busy(**fields: str) -> ServiceUnavailableError:
    log.warning("database_busy", **fields)
    return ServiceBusyError(BUSY_RETRY_AFTER_SECONDS)


async def _database_error(request: Request, error: Exception) -> JSONResponse:
    """A database error nobody translated where its business context was known."""
    error = cast(DBAPIError, error)
    sqlstate = _sqlstate(error)
    if error.connection_invalidated or (sqlstate and (sqlstate[:2] == "08" or sqlstate in GONE)):
        return render(await _unavailable(request, sqlstate or "connection_lost"))
    if sqlstate in BUSY:
        return render(_busy(sqlstate=sqlstate))
    translated = _constraint_error(error, sqlstate) if sqlstate else None
    if translated is None:
        # Anything else is a bug: the 500 path logs it and reports it.
        raise error
    return render(translated)


async def _pool_timeout(_request: Request, _error: Exception) -> JSONResponse:
    return render(_busy(sqlstate="pool_timeout"))


async def _connection_failed(request: Request, error: Exception) -> JSONResponse:
    """The database could not be reached: refused, a bad host, or silent past the connect timeout.

    asyncpg raises these as plain `OSError`s (`ConnectionRefusedError`, `socket.gaierror`,
    `TimeoutError`) before a connection exists, so SQLAlchemy has no driver error to wrap; a
    refusal by the server itself (a wrong password) arrives as `DBAPIError`. Catching `OSError` and
    no wider is the fix CannObserv/notifier #147 measured on SQLAlchemy 2.0 and 2.1. No other client
    here lets an `OSError` out (redis-py and httpx wrap theirs, checked 21 Nov; Clerk's SDK sends
    through httpx, and a dead Clerk raises `httpx.ConnectError`, 02-01), so it means the database.
    A later client must be checked the same way.
    """
    return render(await _unavailable(request, type(error).__name__))


async def _no_row(_request: Request, _error: Exception) -> JSONResponse:
    # NoResultFound carries no table; repositories use `one_or_none()` and raise their area's
    # `<ENTITY>_NOT_FOUND`, so this is only the safety net.
    return render(NotFoundError(ErrorCode.NOT_FOUND, "Nothing was found"))


INTERNAL_MESSAGE = "Something went wrong on our side. Please try again."


def log_bug(error: BaseException, *, response_started: bool = False) -> None:
    """A bug is logged once, with its traceback; the error-level line goes to Sentry through its
    logging integration (one event: its dedupe drops the same exception if it is seen again)."""
    log.error("unhandled_error", exc_info=error, response_started=response_started)
    # The type only on the request's span: a message can repeat what the code was working on (a
    # database error names the value that broke a key); the full error is in the log and Sentry
    # (low-level 7, Personal data).
    span = trace.get_current_span()
    if span.is_recording():
        span.add_event("exception", {"exception.type": type(error).__qualname__})


def internal_error_response() -> JSONResponse:
    return _respond(
        ErrorBody(
            code=ErrorCode.INTERNAL_SERVER_ERROR,
            message=INTERNAL_MESSAGE,
            status=HTTPStatus.INTERNAL_SERVER_ERROR,
            override=False,
            errors=[],
        )
    )


async def unhandled_error(_request: Request, error: Exception) -> JSONResponse:
    """On Starlette's ServerErrorMiddleware: a bug in one of our own middleware. A route's bug is
    answered by the safety net inside them (`core/middleware.py`), with the security headers."""
    log_bug(error)
    return internal_error_response()


def _openapi_with_400(app: FastAPI) -> dict[str, Any]:
    """FastAPI documents its 422 on every route; ours answer 400 `ErrorBody` (`fastapi/api.md`).
    It also writes an error's model under the route's own media type, so on a stream route the
    errors, which are JSON, are moved back to `application/json`."""
    if app.openapi_schema:
        return app.openapi_schema
    document = get_openapi(title=app.title, version=app.version, routes=app.routes)
    for path in document.get("paths", {}).values():
        for operation in path.values():
            operation["responses"].pop("422", None)
            for status, response in operation["responses"].items():
                content = response.get("content", {})
                if status >= "400" and "text/event-stream" in content:
                    content["application/json"] = content.pop("text/event-stream")
    schemas = document.get("components", {}).get("schemas", {})
    for name in ("HTTPValidationError", "ValidationError"):
        schemas.pop(name, None)
    app.openapi_schema = jsonable_encoder(document)
    return app.openapi_schema


# Every route documents the 400 it can answer, in the shared shape.
RESPONSES: dict[int | str, dict[str, Any]] = {
    400: {"model": ErrorBody, "description": "Validation failed"},
    # Every route can be refused by the IP limits (3.9); `Retry-After` says how long to wait.
    429: {"model": ErrorBody, "description": "Too many requests: RATE_LIMITED"},
}


def install(app: FastAPI) -> None:
    app.add_exception_handler(AppError, _app_error)
    app.add_exception_handler(RequestValidationError, _validation_error)
    app.add_exception_handler(StarletteHTTPException, _http_error)
    app.add_exception_handler(DBAPIError, _database_error)
    app.add_exception_handler(PoolTimeoutError, _pool_timeout)
    app.add_exception_handler(OSError, _connection_failed)
    app.add_exception_handler(NoResultFound, _no_row)
    # On Starlette's ServerErrorMiddleware: a bug anywhere, our own middleware included (D23).
    app.add_exception_handler(Exception, unhandled_error)
    app.openapi = lambda: _openapi_with_400(app)  # type: ignore[method-assign]
