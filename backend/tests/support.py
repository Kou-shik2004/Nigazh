import asyncio
import base64
import json
import os
import threading
from collections.abc import AsyncIterator, Callable, Iterator
from contextlib import asynccontextmanager, contextmanager
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from typing import Any, Literal

import asyncpg
import boto3
import httpx
from alembic import command
from alembic.config import Config
from asgi_lifespan import LifespanManager
from botocore.config import Config as BotoConfig
from fastapi import FastAPI
from opentelemetry.sdk.metrics import Counter, Histogram
from opentelemetry.sdk.metrics.export import AggregationTemporality, InMemoryMetricReader
from opentelemetry.sdk.trace import ReadableSpan
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter
from pydantic import SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict
from redis.asyncio import Redis
from sentry_sdk.envelope import Envelope
from sentry_sdk.transport import Transport
from sqlalchemy import text
from types_boto3_s3 import S3Client
from types_boto3_s3.type_defs import ObjectIdentifierTypeDef

from src import main
from src.accounts import models as accounts_models
from src.bookings import models as bookings_models
from src.core import config, database
from src.notifications import models as notifications_models
from src.payments import models as payments_models
from src.queue import models as queue_models
from src.reservations import models as reservations_models
from src.shows import models as shows_models
from tests import tokens


class TestServices(BaseSettings):
    """Where the real services are, from the TEST_ variables only (low-level 6)."""

    __test__ = False
    model_config = SettingsConfigDict(env_prefix="TEST_")

    postgres_host: str = "127.0.0.1"
    postgres_port: int = 5432
    # The master user: creates each worker's database.
    postgres_user: str = "concert"
    postgres_password: SecretStr
    migrator_password: SecretStr
    app_password: SecretStr
    readonly_password: SecretStr
    # The two in-memory stores (3.11); locally the cache store is published on 6380.
    store_host: str = "127.0.0.1"
    store_port: int = 6379
    store_password: SecretStr
    cache_host: str = "127.0.0.1"
    cache_port: int = 6380
    cache_password: SecretStr
    # Mailpit (3.26): SMTP and its API. The second one has its chaos switched on, for the tests of
    # the refusals only, so a fault set there never reaches another test's email.
    mailpit_host: str = "127.0.0.1"
    mailpit_smtp_port: int = 1025
    mailpit_api_port: int = 8025
    mailpit_faults_host: str = "127.0.0.1"
    mailpit_faults_smtp_port: int = 1026
    mailpit_faults_api_port: int = 8026
    # The Poster store (3.18, SeaweedFS): its S3 address and the one key it accepts.
    posters_store_url: str = "http://127.0.0.1:8333"
    posters_access_key_id: str
    posters_secret_access_key: SecretStr


BACKEND = Path(__file__).resolve().parent.parent
SERVICES = TestServices()
# A CA certificate made for the tests (its key was thrown away): stands in for the RDS bundle.
TEST_CA = Path(__file__).parent / "fixtures" / "test-ca.pem"
# The values production requires besides Sentry, so a production test checks only its own rule.
PRODUCTION_READY: dict[str, Any] = {
    "database_password": "k" * 32,
    "database_ssl_mode": "verify-full",
    "database_ssl_root_cert": TEST_CA,
    "store_password": "s" * 32,
    "cache_password": "c" * 32,
    "client_ip_source": "cloudfront",
    "otlp_endpoint": "http://collector:4318",
}
# pytest-xdist names its workers gw0, gw1, ...; a run without xdist is one worker.
WORKER = os.environ.get("PYTEST_XDIST_WORKER", "gw0")
DATABASE = f"concert_test_{WORKER}"
# The store's script cache belongs to the whole server, not to one database number: the tests that
# empty it share one worker, so none empties it under another's check (v1-1 12).
SCRIPT_CACHE_GROUP = "script_cache"
# This worker's own Poster bucket: a listing (job 12) never sees another worker's files.
POSTERS_BUCKET = f"concert-test-{WORKER}"
MIGRATOR = "concert_migrator"
# This worker's database number in both stores: 0 and 1 are the app's and Celery's (low-level 8).
STORE_DB = 2 + int(WORKER.removeprefix("gw"))


def core_values(**core: Any) -> dict[str, Any]:
    """This worker's core settings: its own database and store database numbers."""
    return {
        "environment": "test",
        "release": "test-release",
        "database_host": SERVICES.postgres_host,
        "database_port": SERVICES.postgres_port,
        "database_name": DATABASE,
        "database_user": "concert_app",
        "database_password": SERVICES.app_password,
        "database_ssl_mode": "disable",
        # The broker shares this worker's number with the kept store: the tests never use Celery's.
        "store_url": f"redis://{SERVICES.store_host}:{SERVICES.store_port}/{STORE_DB}",
        "store_password": SERVICES.store_password,
        "broker_url": f"redis://{SERVICES.store_host}:{SERVICES.store_port}/{STORE_DB}",
        "cache_url": f"redis://{SERVICES.cache_host}:{SERVICES.cache_port}/{STORE_DB}",
        "cache_password": SERVICES.cache_password,
        # Above the 1 s of production: a loaded CI runner stalls for about 1 s, and a test about
        # something else then met a paused booking. The hung-store tests set their own value.
        "store_command_timeout_seconds": 5,
        "client_ip_source": "connection",
        # Out of the way: a test about something else must not meet the limiter (a refused request
        # changes nothing, so a walk over many routes would pass without calling them). The tests
        # of the limits set their own values.
        "ip_limit_per_minute": 1_000_000,
        "no_cookie_limit_per_minute": 1_000_000,
        "browse_limit_per_minute": 1_000_000,
        "search_limit_per_minute": 1_000_000,
        "seat_map_limit_per_minute": 1_000_000,
        "reserve_limit_per_minute": 1_000_000,
        "reserve_global_limit_per_second": 1_000_000,
        "start_payment_limit_per_minute": 1_000_000,
        "start_payment_global_limit_per_second": 1_000_000,
        # httpx's base URL, and the address the process tests call.
        "allowed_hosts": ["test", "127.0.0.1"],
    } | core


# Svix's signing secret is `whsec_` and base64. Built at run time, so the source holds no text that
# looks like a key to a history scan.
WEBHOOK_SECRET = "whsec_" + base64.b64encode(b"w" * 24).decode()


def accounts_values(**accounts: Any) -> dict[str, Any]:
    """The accounts settings: a made-up Clerk secret key (`respx` or a fixture answers every Clerk
    call) and the test signing key's public half as Clerk's token key (`tests/tokens.py`)."""
    return {
        "clerk_secret_key": "sk_test_" + "k" * 40,
        "clerk_webhook_secret": WEBHOOK_SECRET,
        "clerk_jwt_key": tokens.PUBLIC_PEM,
        "clerk_issuer": tokens.ISSUER,
        "authorized_parties": [tokens.PARTY],
        # Readable stand-ins, not key-shaped text (a history scan keeps a hit for good).
        "device_cookie_signing_key_id": "1",
        "device_cookie_keys": {"1": "d" * 40},
    } | accounts


def accounts_settings(**accounts: Any) -> accounts_models.AccountsSettings:
    return accounts_models.AccountsSettings.model_validate(accounts_values(**accounts))


# Razorpay's webhook secret is text we choose (3.7): a readable stand-in, not key-shaped.
WEBHOOK_TEST_SECRET = "example-not-a-real-webhook-secret"  # noqa: S105


def payments_values(**payments: Any) -> dict[str, Any]:
    """Readable stand-ins for Razorpay's keys, not key-shaped text (a history scan keeps a hit)."""
    return {
        "razorpay_key_id": "rzp_test_example-not-a-real-key",
        "razorpay_key_secret": "example-not-a-real-secret",
        "razorpay_webhook_secret": WEBHOOK_TEST_SECRET,
    } | payments


def notifications_values(**notifications: Any) -> dict[str, Any]:
    """Mailpit in plain mode; it accepts any login. A readable stand-in password."""
    return {
        "smtp_host": SERVICES.mailpit_host,
        "smtp_port": SERVICES.mailpit_smtp_port,
        "smtp_user": "concert-tests",
        "smtp_password": "example-not-a-real-smtp-password",
        "smtp_plain": True,
        "sender_name": "Nigazh",
        "sender_address": "tickets@concert.example",
        "public_base_url": "http://concert.example",
    } | notifications


# What production's email settings look like (STARTTLS, a real relay, https links), so a production
# test checks only its own rule; the email rules have their own tests.
PRODUCTION_EMAIL: dict[str, Any] = {
    "smtp_host": "smtp-relay.example.net",
    "smtp_port": 587,
    "smtp_plain": False,
    "public_base_url": "https://tickets.example.in",
}


# Production reaches AWS itself with the server's role: no endpoint and no keys (S2).
PRODUCTION_POSTERS: dict[str, Any] = {
    "posters_endpoint_url": None,
    "posters_access_key_id": None,
    "posters_secret_access_key": None,
    "posters_public_base_url": "https://tickets.example.com",
}


def notifications_settings(**notifications: Any) -> notifications_models.NotificationsSettings:
    return notifications_models.NotificationsSettings.model_validate(
        notifications_values(**notifications)
    )


def payments_settings(**payments: Any) -> payments_models.PaymentsSettings:
    return payments_models.PaymentsSettings.model_validate(payments_values(**payments))


def reservations_settings(**reservations: Any) -> reservations_models.ReservationSettings:
    """Seconds, and not the defaults (300 and 30): a value the code never read fails."""
    return reservations_models.ReservationSettings.model_validate(
        {"length_seconds": 7, "lock_grace_seconds": 2} | reservations
    )


def bookings_values(**bookings: Any) -> dict[str, Any]:
    """3 days, not the default 7: a value the code never read fails. A readable QR key, not
    key-shaped text (a history scan keeps a hit for good)."""
    return {
        "refund_request_window_seconds": 3 * 24 * 60 * 60,
        "qr_signing_key_id": "1",
        "qr_keys": {"1": "q" * 40},
    } | bookings


def bookings_settings(**bookings: Any) -> bookings_models.BookingsSettings:
    return bookings_models.BookingsSettings.model_validate(bookings_values(**bookings))


def shows_values(**shows: Any) -> dict[str, Any]:
    """This worker's bucket on the local store; the timeouts are not the defaults (2 and 4), so a
    value the code never read fails."""
    return {
        "posters_bucket": POSTERS_BUCKET,
        "posters_region": "eu-west-3",
        "posters_endpoint_url": SERVICES.posters_store_url,
        "posters_access_key_id": SERVICES.posters_access_key_id,
        "posters_secret_access_key": SERVICES.posters_secret_access_key,
        "posters_public_base_url": f"{SERVICES.posters_store_url}/{POSTERS_BUCKET}",
        "posters_connect_timeout_seconds": 1.5,
        "posters_read_timeout_seconds": 3,
    } | shows


def shows_settings(**shows: Any) -> shows_models.ShowsSettings:
    return shows_models.ShowsSettings.model_validate(shows_values(**shows))


def posters_admin() -> S3Client:
    """A plain boto3 client of the tests, not the app's: it sets up and reads the store."""
    return boto3.client(
        "s3",
        endpoint_url=SERVICES.posters_store_url,
        aws_access_key_id=SERVICES.posters_access_key_id,
        aws_secret_access_key=SERVICES.posters_secret_access_key.get_secret_value(),
        region_name="us-east-1",
        config=BotoConfig(s3={"addressing_style": "path"}),
    )


def empty_bucket(s3: S3Client) -> None:
    for page in s3.get_paginator("list_objects_v2").paginate(Bucket=POSTERS_BUCKET):
        keys: list[ObjectIdentifierTypeDef] = [
            {"Key": item["Key"]} for item in page.get("Contents", [])
        ]
        if keys:
            s3.delete_objects(Bucket=POSTERS_BUCKET, Delete={"Objects": keys, "Quiet": True})


def queue_values(**queue: Any) -> dict[str, Any]:
    """Readable stand-ins for the Turnstile secret (`respx` or a fixture answers every Turnstile
    call) and the pass key."""
    return {
        "turnstile_secret_key": "example-not-a-real-turnstile-secret",
        "turnstile_hostname": "tickets.example.test",
        "pass_signing_key_id": "1",
        "pass_keys": {"1": "p" * 40},
    } | queue


def queue_settings(**queue: Any) -> queue_models.QueueSettings:
    return queue_models.QueueSettings.model_validate(queue_values(**queue))


def make_settings(**core: Any) -> config.Settings:
    """Test settings built from arguments only, so the machine's environment never leaks in.

    Another area's own values: `dataclasses.replace(make_settings(), accounts=...)`.
    """
    return config.Settings(
        core=config.CoreSettings.model_validate(core_values(**core)),
        accounts=accounts_settings(),
        reservations=reservations_settings(),
        payments=payments_settings(),
        bookings=bookings_settings(),
        notifications=notifications_settings(
            **(PRODUCTION_EMAIL if core.get("environment") == "production" else {})
        ),
        shows=shows_settings(
            **(PRODUCTION_POSTERS if core.get("environment") == "production" else {})
        ),
        queue=queue_settings(),
    )


def _env_text(value: Any) -> str:
    if isinstance(value, SecretStr):
        return value.get_secret_value()
    if isinstance(value, list | dict):
        return json.dumps(value)
    return str(value)


def settings_env(**core: Any) -> dict[str, str]:
    """The same settings as the environment variables a real process reads (`python -m src`)."""
    env = {f"CONCERT_CORE_{name.upper()}": _env_text(v) for name, v in core_values(**core).items()}
    for name, value in accounts_values().items():
        env[f"CONCERT_ACCOUNTS_{name.upper()}"] = _env_text(value)
    for name, value in payments_values().items():
        env[f"CONCERT_PAYMENTS_{name.upper()}"] = _env_text(value)
    for name, value in bookings_values().items():
        env[f"CONCERT_BOOKINGS_{name.upper()}"] = _env_text(value)
    for name, value in queue_values().items():
        env[f"CONCERT_QUEUE_{name.upper()}"] = _env_text(value)
    for name, value in notifications_values().items():
        env[f"CONCERT_NOTIFICATIONS_{name.upper()}"] = _env_text(value)
    for name, value in shows_values().items():
        env[f"CONCERT_SHOWS_{name.upper()}"] = _env_text(value)
    return env


def migration_settings() -> config.MigrationSettings:
    return config.MigrationSettings(
        database_user=MIGRATOR, database_password=SERVICES.migrator_password
    )


# One exporter and one reader per worker process: OpenTelemetry's providers are global and can be
# set once (conftest.py installs them). A test reads what its own requests made, because both are
# emptied before each test. Counters and histograms are read as changes since the last read.
SPANS = InMemorySpanExporter()
READER = InMemoryMetricReader(
    preferred_temporality={
        Counter: AggregationTemporality.DELTA,
        Histogram: AggregationTemporality.DELTA,
    }
)


def finished_spans() -> tuple[ReadableSpan, ...]:
    return SPANS.get_finished_spans()


def metric_snapshot() -> dict[str, list[Any]]:
    """The data points of every metric recorded since the last read, by name.

    One read takes the changes of all metrics, not of one: a test that checks two metrics reads
    once and looks at both.
    """
    data = READER.get_metrics_data()
    found: dict[str, list[Any]] = {}
    if data is not None:
        for resource in data.resource_metrics:
            for scope in resource.scope_metrics:
                for metric in scope.metrics:
                    found.setdefault(metric.name, []).extend(metric.data.data_points)
    return found


def metric_points(name: str) -> list[Any]:
    """The data points of one metric recorded since the last read (which empties every metric)."""
    return metric_snapshot().get(name, [])


class Recording(Transport):
    """Keeps Sentry's events in memory instead of sending them: `get_client().transport = ...`."""

    def __init__(self) -> None:
        super().__init__()
        self.events: list[Any] = []

    def capture_envelope(self, envelope: Envelope) -> None:
        event = envelope.get_event()
        if event is not None:
            self.events.append(event)

    def of(self, request_id: str) -> list[Any]:
        """The events of one request. Sentry's client is one per process, so a test also records
        what an earlier test of its worker leaves behind: OpenTelemetry's "Failed to detach
        context", logged when a stream closed by the garbage collector ends its span in another
        task, reached a test at 16 workers (v1-1 12; never seen in production's Sentry)."""
        return [event for event in self.events if request_id in json.dumps(event, default=str)]


def store_client(server: Literal["kept", "cache"], db: int = STORE_DB) -> Redis:
    """A plain client on one database number, to see where the app's clients wrote."""
    if server == "kept":
        host, port, password = SERVICES.store_host, SERVICES.store_port, SERVICES.store_password
    else:
        host, port, password = SERVICES.cache_host, SERVICES.cache_port, SERVICES.cache_password
    return Redis(host=host, port=port, db=db, password=password.get_secret_value())


async def connect_as(
    user: str, password: SecretStr, database: str = DATABASE
) -> asyncpg.Connection:
    """A plain driver connection, for checks the app's engine must not be used for."""
    return await asyncpg.connect(
        host=SERVICES.postgres_host,
        port=SERVICES.postgres_port,
        user=user,
        password=password.get_secret_value(),
        database=database,
    )


async def connect_as_master(database: str = "postgres") -> asyncpg.Connection:
    return await connect_as(SERVICES.postgres_user, SERVICES.postgres_password, database)


async def connect_as_migrator(database: str = DATABASE) -> asyncpg.Connection:
    return await connect_as(MIGRATOR, SERVICES.migrator_password, database)


async def migrate(
    direction: Literal["upgrade", "downgrade"], revision: str, database: str = DATABASE
) -> None:
    """Run Alembic as `task migrate` does, with these settings handed to `migrations/env.py`."""
    alembic_config = Config(BACKEND / "alembic.ini")
    alembic_config.attributes["core"] = make_settings(database_name=database).core
    alembic_config.attributes["migration"] = migration_settings()
    # env.py runs its own event loop (asyncio.run), so it gets a thread of its own.
    step = command.upgrade if direction == "upgrade" else command.downgrade
    await asyncio.to_thread(step, alembic_config, revision)


async def empty_stores(stores: list[Redis]) -> None:
    """The clean start of low-level 8 in the stores: this worker's database number in each."""
    for store in stores:
        await store.flushdb()


async def empty_tables(conn: asyncpg.Connection) -> None:
    """The clean start of low-level 8: one TRUNCATE of every table the migrations made."""
    tables = await conn.fetch(
        "SELECT quote_ident(tablename) AS name FROM pg_tables "
        "WHERE schemaname = 'public' AND tablename <> 'alembic_version'"
    )
    if tables:
        names = ", ".join(row["name"] for row in tables)
        await conn.execute(f"TRUNCATE {names} RESTART IDENTITY CASCADE")


@asynccontextmanager
async def serving(
    app: FastAPI, *, raise_app_exceptions: bool = True
) -> AsyncIterator[httpx.AsyncClient]:
    """An app already built, through its lifespan, with an in-process HTTP client.

    Build the app before `capture_logs()`: `create_app` sets up structlog, which replaces a capture.
    `raise_app_exceptions=False` lets a test read the 500 a bug answers instead of the exception.
    """
    # The harness's own 5 s limit is not under test, and a loaded machine passed it (building the
    # S3 client alone took 6 s).
    async with LifespanManager(app, startup_timeout=30) as manager:
        transport = httpx.ASGITransport(app=manager.app, raise_app_exceptions=raise_app_exceptions)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            yield client


@asynccontextmanager
async def running(settings: config.Settings) -> AsyncIterator[tuple[FastAPI, httpx.AsyncClient]]:
    """The real app, through its lifespan, with an in-process HTTP client."""
    app = main.create_app(settings)
    async with serving(app) as client:
        yield app, client


async def explain(sql: str, params: dict[str, Any], *, sequential_scans: bool = False) -> str:
    """The plan Postgres picks for this statement.

    By default sequential scans are off, which proves an index can serve a query on a table of a
    few rows (always read by a sequential scan otherwise). A test that loaded realistic data and
    ran `ANALYZE` passes `sequential_scans=True`: the plan is then the planner's own choice.
    """
    engine = database.build_engine(make_settings().core)
    try:
        async with engine.begin() as conn:
            if not sequential_scans:
                await conn.execute(text("SET LOCAL enable_seqscan = off"))
            rows = await conn.execute(text(f"EXPLAIN {sql}"), params)
            return "\n".join(row[0] for row in rows)
    finally:
        await engine.dispose()


@contextmanager
def _serving_posts(record: Callable[[str, bytes], None]) -> Iterator[str]:
    """A local server that hands the path and body of every POST to `record`, answering 200."""

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self) -> None:
            record(self.path, self.rfile.read(int(self.headers["Content-Length"])))
            self.send_response(200)
            self.end_headers()

        def log_message(self, format: str, *args: Any) -> None:
            return

    server = HTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.server_port}"
    finally:
        server.shutdown()
        thread.join()


@contextmanager
def collector() -> Iterator[tuple[str, list[str]]]:
    """A local server that records the path of every POST, answering 200."""
    paths: list[str] = []
    with _serving_posts(lambda path, _body: paths.append(path)) as endpoint:
        yield endpoint, paths


@contextmanager
def collector_with_bodies() -> Iterator[tuple[str, list[tuple[str, bytes]]]]:
    """The same, keeping each request's body as well (OTLP protobuf)."""
    posts: list[tuple[str, bytes]] = []
    with _serving_posts(lambda path, body: posts.append((path, body))) as endpoint:
        yield endpoint, posts


def within[T](seconds: float, call: Callable[[], T]) -> T:
    """Run a blocking call in a thread and fail the test if it has not ended in `seconds`.

    A library that retries (the Clerk SDK's default backs off for up to an hour) would otherwise
    hang the run when a hand break turns its retries on (lessons/testing.md, deadlines). The
    thread is a daemon, so a call still retrying does not hold the process open. Whatever the call
    raises is raised here.
    """
    outcome: list[tuple[bool, Any]] = []

    def target() -> None:
        try:
            outcome.append((True, call()))
        except BaseException as error:  # noqa: BLE001  # handed to the caller below
            outcome.append((False, error))

    thread = threading.Thread(target=target, daemon=True)
    thread.start()
    thread.join(seconds)
    assert outcome, f"the call had not ended after {seconds} s"
    ok, value = outcome[0]
    if not ok:
        raise value
    return value  # type: ignore[no-any-return]


async def forget_scripts(store: Redis, *shas: str) -> list[bool]:
    """`SCRIPT FLUSH` until none of `shas` is cached, as after a store restart, and what the store
    then holds. Other workers load the same scripts at any moment (their app starts and calls), so
    one flush may be undone before the check reads it."""
    deadline = asyncio.get_running_loop().time() + 5
    while True:
        await store.script_flush()
        cached = await store.script_exists(*shas)
        if not any(cached) or asyncio.get_running_loop().time() > deadline:
            return cached
