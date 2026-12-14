"""The app factory and its lifespan: the one place every client is built from the settings."""

import asyncio
import signal
from collections.abc import AsyncIterator, Awaitable, Callable, Sequence
from contextlib import AbstractAsyncContextManager, asynccontextmanager, suppress
from functools import partial
from types import FrameType
from typing import Any

import httpx
import structlog
from anyio import to_thread
from fastapi import APIRouter, Depends, FastAPI
from fastapi.routing import APIRoute
from redis.asyncio import Redis
from svix.webhooks import Webhook

from src.accounts import client as clerk_client
from src.accounts import models as accounts_models
from src.accounts import router as accounts_router
from src.accounts import service as accounts_service
from src.admin import router as admin_router
from src.bookings import router as bookings_router
from src.bookings import service as bookings_service
from src.core import (
    celery_app,
    config,
    copies,
    database,
    errors,
    health,
    loops,
    middleware,
    power,
    ratelimit,
    sse,
    stores,
    telemetry,
)
from src.core import logging as core_logging
from src.organizers import router as organizers_router
from src.payments import client as payments_client
from src.payments import router as payments_router
from src.payments import service as payments_service
from src.queue import client as turnstile_client
from src.queue import passes as queue_passes
from src.queue import pauses as queue_pauses
from src.queue import router as queue_router
from src.queue import service as queue_service
from src.reservations import networks as reservations_networks
from src.reservations import router as reservations_router
from src.reservations import service as reservations_service
from src.shows import client as posters_client
from src.shows import router as shows_router

log = structlog.get_logger(__name__)


API_V1 = "/api/v1"


def operation_id(route: APIRoute) -> str:
    """`<tag>-<name>`: stable operation IDs and generated client names (`fastapi/api.md`).

    FastAPI 0.162 calls it when it first builds an included route (the first request, or the
    OpenAPI document), so a route without a tag fails then; the whole-app tests build the document.
    """
    if not route.tags:
        raise TypeError(f"{route.path}: every route needs a tag (its operation ID is <tag>-<name>)")
    return f"{route.tags[0]}-{route.name}"


def _open_limits(app: FastAPI, settings: config.Settings) -> None:
    """The rate limiter, its limits, the Reservation and Booking settings, the QR signer and the
    queue passes: state the routes read."""
    app.state.limiter = ratelimit.Limiter(app.state.store)
    app.state.group_limits = ratelimit.group_limits(settings.core)
    app.state.global_caps = ratelimit.global_caps(settings.core)
    app.state.reservation_settings = settings.reservations
    # Read once per process; a line that is not a network stops the start (12-09).
    app.state.data_centers = reservations_networks.shipped()
    app.state.bookings_settings = settings.bookings
    app.state.qr_signer = bookings_service.QrSigner(settings.bookings)
    app.state.queue_passes = queue_passes.QueuePasses(settings.queue)
    app.state.queue_settings = settings.queue
    app.state.seat_map_admitter = queue_service.SeatMapAdmitter(
        app.state.store, app.state.queue_passes, settings.queue
    )
    log.info(
        "queue_ready",
        countdown_seconds=app.state.queue_settings.countdown_seconds,
        device_accounts_per_show=app.state.queue_settings.device_accounts_per_show,
    )


def _open_thread_pool(size: int) -> Callable[[], None]:
    """Set the size of the pool every blocking call shares (D28); the answer puts it back, because
    tests run many apps on one event loop."""
    limiter = to_thread.current_default_thread_limiter()
    before = limiter.total_tokens
    limiter.total_tokens = size
    # Read back from the limiter, not the settings: proof the setting reached it (P71).
    log.info("thread_pool_ready", size=limiter.total_tokens)
    telemetry.watch_threads(limiter)

    def put_back() -> None:
        limiter.total_tokens = before

    return put_back


def _open_database(app: FastAPI, core: config.CoreSettings) -> Callable[[], Awaitable[None]]:
    """The engine, then the database's power (`core/power.py`), asked only when the database
    fails a check: no AWS call at start otherwise. The answer closes both, in reverse."""
    # Built here, not at import, so tests point it at their own database (low-level 6).
    app.state.engine = database.build_engine(core)
    database.log_ready(app.state.engine)
    app.state.power = power.build(core)
    power.log_ready(app.state.power)

    async def close() -> None:
        if app.state.power is not None:
            app.state.power.close()
        await app.state.engine.dispose()

    return close


def _open_sender(app: FastAPI, core: config.CoreSettings) -> None:
    """The sender every task goes out with (`core/jobs.py`). No connection opens until the first
    send, so a broker that is down never stops the start (3.14)."""
    app.state.celery = celery_app.build_sender(core)
    celery_app.log_ready(app.state.celery)


def _open_clerk(app: FastAPI, settings: config.Settings) -> httpx.AsyncClient:
    """Clerk's client on its own HTTP client, which the lifespan closes."""
    http = clerk_client.build_http()
    app.state.clerk = clerk_client.build_client(settings.accounts, http)
    clerk_client.log_ready(app.state.clerk)
    return http


def _open_clerk_and_turnstile(
    app: FastAPI, settings: config.Settings
) -> Callable[[], Awaitable[None]]:
    """Clerk's client, then the CAPTCHA check's; no call at start, as both are outside services
    (3.14). The answer closes both, in reverse."""
    clerk_http = _open_clerk(app, settings)
    app.state.turnstile = turnstile_client.build_client(settings.queue)
    turnstile_client.log_ready(app.state.turnstile)

    async def close() -> None:
        await app.state.turnstile.aclose()
        await clerk_http.aclose()

    return close


def _open_razorpay(app: FastAPI, settings: config.Settings) -> Callable[[], None]:
    """The Razorpay client and the sync kept-store client its breaker uses (pybreaker is
    synchronous, 3.7). The answer closes both."""
    store = stores.build_sync_kept_client(settings.core)
    app.state.razorpay = payments_client.build_client(
        settings.payments, store, connections=settings.core.thread_pool_size
    )
    app.state.payments_settings = settings.payments
    telemetry.watch_breaker(app.state.razorpay.breaker)
    payments_client.log_ready(app.state.razorpay)

    def close() -> None:
        app.state.razorpay.close()
        store.close()

    return close


def _open_payments_and_posters(app: FastAPI, settings: config.Settings) -> Callable[[], None]:
    """Razorpay's client, then the Poster store's. The store is not checked at start: an outside
    service (3.14); the upload answers 503 while it is down. The answer closes both, in reverse."""
    close_razorpay = _open_razorpay(app, settings)
    app.state.posters = posters_client.build_client(settings.shows)
    posters_client.log_ready(app.state.posters)

    def close() -> None:
        app.state.posters.close()
        close_razorpay()

    return close


def _drain_on_sigterm(
    app: FastAPI, loop: asyncio.AbstractEventLoop
) -> tuple[Any, Callable[[int, FrameType | None], None]]:
    """The draining state and this copy's live streams, with the SIGTERM handler that drains them.

    3.14: Uvicorn installs its SIGTERM handler with `signal.signal` before the lifespan starts
    (0.54, `Server.capture_signals`). Ours sets the draining flag, so health answers 503, closes
    the streams, then hands the signal on, so Uvicorn's graceful shutdown still runs. The answer
    is Uvicorn's handler, which the lifespan puts back, and ours, which it installs."""
    app.state.draining = False
    app.state.streams = sse.StreamHub(
        app.state.store,
        accounts_models.STREAMS_CLOSE_CHANNEL,
        partial(accounts_service.not_active, app.state.engine),
    )
    uvicorn_handler = signal.getsignal(signal.SIGTERM)

    def on_sigterm(signum: int, frame: FrameType | None) -> None:
        app.state.draining = True
        # Here, not at the lifespan's end: Uvicorn waits for every open answer before it runs
        # that, and a stream never ends by itself. Handed to the loop, which may be in the middle
        # of writing an event.
        loop.call_soon_threadsafe(app.state.streams.close_all)
        if callable(uvicorn_handler):
            uvicorn_handler(signum, frame)

    return uvicorn_handler, on_sigterm


async def _let_in(app: FastAPI, watch: queue_pauses.StoreWatch, store: Redis) -> None:
    gateway_down = partial(payments_service.gateway_down, store, app.state.razorpay)
    await watch.run(
        store,
        partial(
            queue_service.let_in_all,
            app.state.engine,
            store,
            app.state.queue_passes,
            app.state.queue_settings,
            gateway_down,
        ),
    )


async def _push_places(app: FastAPI, store: Redis) -> None:
    await queue_service.push_places(app.state.streams, store, app.state.queue_passes)


def _start_live_updates(app: FastAPI) -> Callable[[], Awaitable[None]]:
    """The subscriber that feeds this copy's streams, and the jobs on a short clock (low-level 9).
    The answer cancels them, before the store clients close."""
    store = app.state.store
    jobs: dict[str, tuple[float, Callable[[Redis], Awaitable[None]]]] = {
        "seat_flush": (
            reservations_service.FLUSH_SECONDS,
            reservations_service.flush_seat_changes,
        ),
        "reservation_sweep": (
            reservations_service.SWEEP_SECONDS,
            partial(
                reservations_service.sweep_ended_reservations,
                grab_ms=app.state.reservation_settings.grab_ms,
            ),
        ),
        "queue_let_in": (
            queue_service.LET_IN_SECONDS,
            partial(_let_in, app, queue_pauses.StoreWatch(app.state.streams)),
        ),
        "queue_places": (
            queue_service.PLACES_SECONDS,
            partial(_push_places, app),
        ),
    }
    tasks = [asyncio.create_task(app.state.streams.listen())] + [
        asyncio.create_task(loops.every(seconds, partial(job, store), name=name))
        for name, (seconds, job) in jobs.items()
    ]

    async def stop() -> None:
        for task in tasks:
            task.cancel()
        for task in tasks:
            with suppress(asyncio.CancelledError):
                await task

    return stop


def _lifespan(settings: config.Settings) -> Callable[[FastAPI], AbstractAsyncContextManager[None]]:
    """Opens every client from the settings and closes them in the reverse order (3.14)."""
    core = settings.core

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        put_back_thread_pool = _open_thread_pool(core.thread_pool_size)

        # First, so every client opened below has its spans recorded; closed last (3.14).
        providers = telemetry.start(core, "api")
        loop = asyncio.get_running_loop()
        debug_before = loop.get_debug()
        # Coverage 04: in development, log every callback that holds the event loop over 100 ms.
        loop.set_debug(core.environment is config.Environment.DEVELOPMENT)
        close_database = _open_database(app, core)
        clients = stores.build_clients(core)
        # The copies are opened last, so they close first.
        app.state.store, app.state.broker, app.state.cache, app.state.copies = (
            clients["kept"],
            clients["broker"],
            clients["cache"],
            await copies.open_copies(core),
        )
        for name, client in clients.items():
            stores.log_ready(name, client)
        _open_sender(app, core)
        # No line of its own: the limiter counts through the kept store's client, whose line above
        # reads back the timeouts it works under.
        _open_limits(app, settings)
        close_payments_and_posters = _open_payments_and_posters(app, settings)
        close_clerk_and_turnstile = _open_clerk_and_turnstile(app, settings)
        app.state.token_check = accounts_router.build_token_check(settings.accounts)
        app.state.clerk_webhook = Webhook(settings.accounts.clerk_webhook_secret.get_secret_value())
        accounts_router.log_token_check_ready(app.state.token_check)
        # The demo logins a deletion request refuses (V1.1 03), in lower case for the compare.
        app.state.demo_emails = frozenset(e.lower() for e in settings.accounts.demo_emails)
        app.state.environment = core.environment.value
        uvicorn_handler, on_sigterm = _drain_on_sigterm(app, loop)

        try:
            # The same list the health route checks (3.14, D39): the database stops the start,
            # unless it sleeps on purpose.
            checks = await health.check_at_start(
                {
                    "database": app.state.engine,
                    "kept": app.state.store,
                    "broker": app.state.broker,
                    "cache": app.state.cache,
                },
                app.state.power,
            )
            # Only a store that answered can name its server or check a script (3.14: a store
            # that is down leaves the app serving degraded).
            answered = {name: client for name, client in clients.items() if not checks[name].error}
            await stores.log_servers(answered)
            if "kept" in answered:
                await stores.load_scripts(app.state.store, stores.SCRIPTS)
            signal.signal(signal.SIGTERM, on_sigterm)
            stop_live_updates = _start_live_updates(app)
            log.info(
                "app_started",
                environment=core.environment.value,
                release=core.release,
                port=core.port,
            )
            try:
                yield
            finally:
                await stop_live_updates()
        finally:
            signal.signal(signal.SIGTERM, uvicorn_handler)
            # Closed in the reverse order of opening (3.14).
            await close_clerk_and_turnstile()
            close_payments_and_posters()
            await app.state.copies.close()
            for client in reversed(clients.values()):
                await client.aclose()
            await close_database()
            loop.set_debug(debug_before)
            put_back_thread_pool()
            log.info("app_stopped")
            if providers is not None:
                await telemetry.stop(providers)

    return lifespan


# Every area's routers, mounted under `/api/v1` (low-level 2, standard 03 Versioning).
API_ROUTERS: tuple[APIRouter, ...] = (
    accounts_router.router,
    accounts_router.deletion_router,
    organizers_router.organizer_router,
    organizers_router.admin_router,
    accounts_router.admin_router,
    admin_router.router,
    shows_router.router,
    shows_router.shows_router,
    shows_router.organizer_router,
    shows_router.admin_router,
    reservations_router.router,
    queue_router.router,
    payments_router.router,
    payments_router.admin_router,
    bookings_router.router,
    bookings_router.organizer_router,
    health.wake_router,
)


def create_app(settings: config.Settings, routers: Sequence[APIRouter] = ()) -> FastAPI:
    """`routers` are more routers mounted after the API's own, under `/api/v1` (the tests' own).

    They are passed in rather than added later because the catch-all must stay the last route.
    """
    config.check_production(settings)
    core = settings.core
    core_logging.configure_logging(core, service="api")
    core_logging.init_sentry(core)

    docs = core.docs_enabled
    app = FastAPI(
        lifespan=_lifespan(settings),
        docs_url="/api/docs" if docs else None,
        openapi_url="/api/openapi.json" if docs else None,
        redoc_url=None,
        # Swagger's OAuth2 redirect page: no OAuth2 flow here (Bearer only), so no public route.
        swagger_ui_oauth2_redirect_url=None,
        responses=errors.RESPONSES,
        dependencies=[Depends(middleware.bind_route)],
        generate_unique_id_function=operation_id,
        # FastAPI's own traces and request metrics (`fastapi/`, Telemetry). No logs: its exception
        # log carries the message and the traceback, and a message can repeat a value (low-level
        # 7, Personal data). The health probe is left out: Docker asks every 10 s, and a 503
        # "draining" answer would count as a 5xx in the alert on errors.
        telemetry={
            "logs": False,
            "exclude": lambda scope: scope["path"] == middleware.HEALTH_PATH,
        },
    )
    errors.install(app)
    # Route order (standard 03, D2): the API, the system routes outside the version prefix, then
    # the catch-all last.
    for router in (*API_ROUTERS, *routers):
        app.include_router(router, prefix=API_V1)
    app.include_router(health.router)
    app.include_router(accounts_router.webhooks)
    app.include_router(payments_router.webhooks)
    app.include_router(errors.catch_all)
    # Low-level 3, Middleware order (D12), outermost first: security headers, host check, IP limits,
    # request context, last visit, access log, body limit, 500 safety net. Each `add_middleware`
    # wraps the ones added before it, so they are added innermost first.
    app.add_middleware(middleware.SafetyNetMiddleware)
    app.add_middleware(middleware.BodyLimitMiddleware)
    app.add_middleware(middleware.AccessLogMiddleware)
    # Inside the request context, so its count of a failed store carries the request's IDs.
    app.add_middleware(middleware.LastVisitMiddleware)
    app.add_middleware(middleware.RequestContextMiddleware, client_ip_source=core.client_ip_source)
    # The IP limits: outside everything that logs or traces (Koushik, round 5), inside the host
    # check.
    app.add_middleware(
        middleware.IpLimitsMiddleware,
        client_ip_source=core.client_ip_source,
        ip_limit_per_minute=core.ip_limit_per_minute,
        no_cookie_limit_per_minute=core.no_cookie_limit_per_minute,
        device_cookies=accounts_service.DeviceCookies(settings.accounts),
    )
    app.add_middleware(middleware.HostCheckMiddleware, allowed_hosts=core.allowed_hosts)
    app.add_middleware(
        middleware.SecurityHeadersMiddleware, hsts_max_age_seconds=core.hsts_max_age_seconds
    )
    return app


def build_app() -> FastAPI:
    """The factory Uvicorn's reloader imports in development.

    `python -m src` has already checked the settings before the reloader starts.
    """
    return create_app(config.load_settings())
