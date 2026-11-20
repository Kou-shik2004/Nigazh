"""One error shape for every answer (D22): typed errors, library errors and database errors all
leave as it."""

from collections.abc import Mapping
from typing import Any, cast

import structlog
from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from opentelemetry import metrics
from pydantic.alias_generators import to_camel
from sqlalchemy.exc import DBAPIError, NoResultFound
from starlette.exceptions import HTTPException as StarletteHTTPException

from src.core.models import ResponseModel

logger = structlog.get_logger()
OPERATIONAL = metrics.get_meter("concert.core").create_counter(
    "concert.errors.operational", description="Operational errors (503, 429), by code"
)

# The database cannot be reached: the site is down until it is back (3.13).
UNAVAILABLE_RETRY_AFTER_SECONDS = 30
# A full pool, a lock jam or a timeout clears in seconds; this keeps clients from hammering
# meanwhile.
BUSY_RETRY_AFTER_SECONDS = 5

INTERNAL_MESSAGE = "Something went wrong on our side. Try again in a moment."


class FieldError(ResponseModel):
    field: str
    error: str


class ErrorAction(ResponseModel):
    type: str
    message: str
    value: str


class ErrorResponse(ResponseModel):
    code: str
    message: str
    status: int
    override: bool
    errors: list[FieldError]
    action: ErrorAction | None


class AppError(Exception):
    """Base of every typed error. A subclass per status holds the defaults, so a raise is one line:
    `raise NotFoundError("SHOW_NOT_FOUND")`."""

    status = 500
    default_message = INTERNAL_MESSAGE

    def __init__(
        self,
        code: str,
        message: str | None = None,
        *,
        override: bool = False,
        errors: list[dict[str, str]] | None = None,
        action: dict[str, str] | None = None,
        headers: dict[str, str] | None = None,
    ) -> None:
        self.code = code
        self.message = message or self.default_message
        self.override = override
        self.errors = errors or []
        self.action = action
        self.headers = headers or {}
        super().__init__(f"{code}: {self.message}")


class BadRequestError(AppError):
    status = 400
    default_message = "The request is not valid."


class NotFoundError(AppError):
    status = 404
    default_message = "Not found."


class MethodNotAllowedError(AppError):
    status = 405
    default_message = "This method is not allowed here."


class ConflictError(AppError):
    status = 409
    default_message = "This conflicts with the current state."


class PayloadTooLargeError(AppError):
    status = 413
    default_message = "The request body is too large."


class ServiceUnavailableError(AppError):
    status = 503
    default_message = "The service is not available right now. Try again in a moment."


def error_response(error: AppError) -> JSONResponse:
    return JSONResponse(
        {
            "code": error.code,
            "message": error.message,
            "status": error.status,
            "override": error.override,
            "errors": error.errors,
            "action": error.action,
        },
        status_code=error.status,
        headers=error.headers,
    )


def internal_error_response() -> JSONResponse:
    """The fixed, safe 500: no message, stack or SQL ever reaches the client."""
    return error_response(AppError("INTERNAL_SERVER_ERROR"))


# Starlette's outer handler runs for an error our safety net already logged and re-raised (a stream
# that
# failed after it started), so the error object is marked once logged and never logged again
# (standard 07).
LOGGED_MARK = "_logged_by_concert"


def log_bug(error: BaseException, **context: Any) -> None:
    """A bug is logged once at error level, with the request context bound in contextvars."""
    if getattr(error, LOGGED_MARK, False):
        return
    setattr(error, LOGGED_MARK, True)
    logger.error("unhandled error", exc_info=error, **context)


# --- Handlers ---

HTTP_STATUS_CODES = {
    404: "NOT_FOUND",
    405: "METHOD_NOT_ALLOWED",
    413: "PAYLOAD_TOO_LARGE",
}
LOCATION_PREFIXES = {"body", "query", "path", "header", "cookie"}


async def handle_app_error(_request: Request, error: Exception) -> JSONResponse:
    error = cast(AppError, error)
    if error.status == ServiceUnavailableError.status:
        _count_operational(error.code)
    return error_response(error)


async def handle_http_exception(_request: Request, error: Exception) -> JSONResponse:
    error = cast(StarletteHTTPException, error)
    code = HTTP_STATUS_CODES.get(error.status_code, "REQUEST_REJECTED")
    return error_response(_typed(error.status_code, code, error.headers))


def _typed(status: int, code: str, headers: Mapping[str, str] | None) -> AppError:
    classes: dict[int, type[AppError]] = {
        404: NotFoundError,
        405: MethodNotAllowedError,
        413: PayloadTooLargeError,
    }
    return classes.get(status, BadRequestError)(code, headers=dict(headers or {}))


def _field_name(location: tuple[Any, ...]) -> str:
    """`("body", "ticketLimit")` becomes `ticketLimit`: camelCase, with `body`, `query` and `path`
    dropped."""
    parts = list(location)
    if parts and parts[0] in LOCATION_PREFIXES:
        parts = parts[1:]
    names = [to_camel(part) if isinstance(part, str) else str(part) for part in parts]
    if not any(isinstance(part, str) for part in parts):
        return "body"
    return ".".join(names)


async def handle_validation_error(_request: Request, error: Exception) -> JSONResponse:
    error = cast(RequestValidationError, error)
    fields = [
        {"field": _field_name(tuple(item["loc"])), "error": item["msg"]} for item in error.errors()
    ]
    return error_response(
        BadRequestError("VALIDATION_FAILED", "Some fields are not valid.", errors=fields)
    )


# --- Database errors, decided by SQLSTATE and constraint name, never by message text ---

BUSY_SQLSTATES = {
    "53300",
    "57014",
    "40P01",
    "40001",
}  # too many connections, timeout, deadlock, serialization


def _entity(name: str) -> str:
    return name.upper()


def translate_database_error(error: DBAPIError) -> AppError | None:
    """The answer for a database error, or None when it is not one we translate (it is a bug)."""
    cause = error.orig.__cause__ if error.orig is not None else None  # asyncpg's own exception
    sqlstate = getattr(cause, "sqlstate", None)
    table = getattr(cause, "table_name", None) or "record"
    column = getattr(cause, "column_name", None)
    constraint = getattr(cause, "constraint_name", None) or ""
    if sqlstate in BUSY_SQLSTATES:
        return ServiceUnavailableError(
            "SERVICE_BUSY", headers={"Retry-After": str(BUSY_RETRY_AFTER_SECONDS)}
        )
    if sqlstate == "23505":
        return ConflictError(
            f"{_entity(table)}_ALREADY_EXISTS", f"A {table} with this value already exists."
        )
    if sqlstate == "23503":
        # `<table>_<column>_fkey`: the column is `<referenced>_id`, so the referenced entity is its
        # prefix.
        referenced = constraint.removeprefix(f"{table}_").removesuffix("_fkey").removesuffix("_id")
        return BadRequestError(
            f"{_entity(referenced or 'record')}_NOT_FOUND",
            f"The referenced {referenced} does not exist.",
        )
    if sqlstate == "23502":
        field = to_camel(column) if column else "unknown"
        return BadRequestError(
            f"{_entity(table)}_REQUIRED",
            "A required value is missing.",
            errors=[{"field": field, "error": "is required"}],
        )
    if sqlstate == "23514":
        return BadRequestError(f"{_entity(table)}_INVALID", f"The {table} is not valid.")
    return None


def database_unavailable() -> ServiceUnavailableError:
    return ServiceUnavailableError(
        "SERVICE_UNAVAILABLE", headers={"Retry-After": str(UNAVAILABLE_RETRY_AFTER_SECONDS)}
    )


async def handle_database_error(_request: Request, error: Exception) -> JSONResponse:
    error = cast(DBAPIError, error)
    translated = translate_database_error(error)
    if translated is None:
        if error.connection_invalidated or isinstance(error.orig, OSError):
            translated = database_unavailable()
        else:
            log_bug(error)
            return internal_error_response()
    if translated.status == ServiceUnavailableError.status:
        _count_operational(translated.code)
        logger.warning("database unavailable", code=translated.code, sqlstate=_sqlstate(error))
    return error_response(translated)


def _sqlstate(error: DBAPIError) -> str | None:
    cause = error.orig.__cause__ if error.orig is not None else None
    return cast(str | None, getattr(cause, "sqlstate", None))


async def handle_os_error(_request: Request, error: Exception) -> JSONResponse:
    """A socket error that reached a route. The driver raises a bare `OSError` for a refused or
    unroutable
    connection and SQLAlchemy does not wrap it. Redis, httpx and boto3 wrap theirs in their own
    error types,
    so in a route this is the database. It is counted and logged as a warning, with its type."""
    logger.warning(
        "database unavailable", code="SERVICE_UNAVAILABLE", error_type=type(error).__name__
    )
    translated = database_unavailable()
    _count_operational(translated.code)
    return error_response(translated)


async def handle_no_result(_request: Request, _error: Exception) -> JSONResponse:
    return error_response(NotFoundError("NOT_FOUND"))


async def handle_unhandled(_request: Request, error: Exception) -> JSONResponse:
    """Starlette's outermost handler: a bug in one of our own middleware. It answers the JSON 500,
    without the security headers (they live in a middleware that may be the one that failed)."""
    log_bug(error)
    return internal_error_response()


def _count_operational(code: str) -> None:
    OPERATIONAL.add(1, {"code": code})


def register_error_handlers(app: FastAPI) -> None:
    app.add_exception_handler(AppError, handle_app_error)
    app.add_exception_handler(RequestValidationError, handle_validation_error)
    app.add_exception_handler(StarletteHTTPException, handle_http_exception)
    app.add_exception_handler(DBAPIError, handle_database_error)
    app.add_exception_handler(OSError, handle_os_error)
    app.add_exception_handler(NoResultFound, handle_no_result)
    app.add_exception_handler(Exception, handle_unhandled)
