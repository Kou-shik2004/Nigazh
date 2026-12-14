"""Core settings, read once at start and passed to `create_app` (low-level 6, 06-config.md)."""

from dataclasses import dataclass, fields
from enum import StrEnum
from typing import Literal, Self

from pydantic import Field, FilePath, HttpUrl, RedisDsn, SecretStr, ValidationError, model_validator
from pydantic_core import PydanticCustomError
from pydantic_settings import BaseSettings, SettingsConfigDict

from src.accounts import models as accounts_models
from src.bookings import models as bookings_models
from src.notifications import models as notifications_models
from src.payments import models as payments_models
from src.queue import models as queue_models
from src.reservations import models as reservations_models
from src.shows import models as shows_models


class Environment(StrEnum):
    DEVELOPMENT = "development"
    TEST = "test"
    STAGING = "staging"
    PRODUCTION = "production"


ClientIpSource = Literal["cloudfront", "connection"]


class CoreSettings(BaseSettings):
    # An empty variable counts as unset, so `CONCERT_CORE_SENTRY_DSN=` is "no DSN", not "".
    model_config = SettingsConfigDict(
        env_prefix="CONCERT_CORE_", env_nested_delimiter="__", env_ignore_empty=True
    )

    environment: Environment
    # The commit SHA the image was built from (standard 09, release on every signal).
    release: str
    port: int = 8000
    # Off unless the environment turns it on: the safe production value (standard 08).
    docs_enabled: bool = False
    # JSON at info is the safe production value; development sets console text and debug (D26).
    log_format: Literal["json", "console"] = "json"
    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR"] = "INFO"
    # AnyIO's default; blocking clients (Razorpay, S3, Celery sends) each hold a thread (D28).
    thread_pool_size: int = Field(default=40, ge=1)
    # Optional integration, switched on by its flag; then its DSN is required (standard 08).
    use_sentry: bool = False
    sentry_dsn: SecretStr | None = None
    # Optional integration: the collector's OTLP address (`http://collector:4318`). Unset, telemetry
    # is off with a warning; production refuses to start without it (low-level 6, 7). The sampler
    # is the SDK's own `OTEL_TRACES_SAMPLER` and `OTEL_TRACES_SAMPLER_ARG`.
    otlp_endpoint: str | None = None

    # The database, reached as the app's own user (low-level 1, D38).
    database_host: str
    database_port: int = 5432
    database_name: str
    database_user: str
    database_password: SecretStr
    # verify-full with the RDS bundle is the production value (low-level 5); the local server has no
    # TLS.
    database_ssl_mode: Literal["disable", "verify-full"] = "verify-full"
    database_ssl_root_cert: FilePath | None = None
    # SQLAlchemy's pool size and overflow, kept by the load test (D29, 17-11): a copy's soak peak
    # was 12; only a copy with no CPU left filled all 15, and more would not help
    # (loadtest/README.md, Sizing).
    database_pool_size: int = Field(default=5, ge=1)
    database_max_overflow: int = Field(default=10, ge=0)
    # SQLAlchemy waits 30 s for a free connection by default; a request should get SERVICE_BUSY long
    # before.
    database_pool_timeout_seconds: float = Field(default=5, gt=0)
    # A connection older than this is replaced at its next checkout (standard 05); SQLAlchemy's
    # documented example.
    database_pool_recycle_seconds: int = Field(default=3600, ge=1)
    database_pool_pre_ping: bool = True
    # asyncpg waits 60 s by default; a database that has not answered in 5 s is treated as down
    # (3.13).
    database_connect_timeout_seconds: float = Field(default=5, gt=0)
    # Server-side limits on every connection (low-level 1). 0 would switch them off, so 1 ms is the
    # floor. 5 s is 100 times a normal 50 ms query and well under the 30 s request limit (D11).
    database_statement_timeout_ms: int = Field(default=5000, ge=1)
    # A transaction never waits on an outside call (standard 05), so 10 s idle inside one is a bug.
    database_idle_in_transaction_timeout_ms: int = Field(default=10000, ge=1)
    # The client's own limit on a query (asyncpg's `command_timeout`), for a hung server that never
    # sends its statement timeout (F1 of the failure runs). It sits just above the 5 s statement
    # timeout, so a slow query is ended by Postgres (a clean 57014, and the work stops there) and
    # only a silent server is ended by the app. 1 s, taken from the soak's p99.9 of 27 ms on a fast
    # machine, ended healthy queries that stalled past a second on the CI runner: 3 random 503s in
    # 2,972 tests (2 Dec), and the production database is a small shared-CPU one. A hung database
    # still answers fast: the breaker on new connections refuses them after 3 failed connects.
    database_command_timeout_seconds: float = Field(default=6, gt=0)
    # The breaker on new connections (standard 07, a dependency that keeps failing): 3 failed
    # connects in a row means down, not a blip; one trial every 5 s finds it back in seconds.
    database_breaker_fail_max: int = Field(default=3, ge=1)
    database_breaker_reset_seconds: float = Field(default=5, gt=0)
    # Ten times a normal query (low-level 7); the load test sets the real value.
    database_slow_query_ms: int = Field(default=500, ge=1)
    # The database's power (the sleeping database, `core/power.py`): RDS's identifier of this
    # database. Unset where there is no RDS (development, CI, staging on the Lenovo): there every
    # database failure is a real one.
    database_instance_id: str | None = Field(default=None, min_length=1)
    # The region of that RDS database; production's, the only one.
    database_region: str = Field(default="ap-southeast-2", min_length=1)
    # Only the tests' fake RDS server; boto3 builds AWS's address from the region otherwise.
    database_power_endpoint_url: HttpUrl | None = None

    # The two in-memory stores (3.11): the kept store (database 0), Celery's broker (the kept
    # store's database 1, its own client) and the cache store. Each password is its own setting,
    # not part of a URL, so the production check's secret rule covers it; the broker is on the
    # kept store's server and uses its password.
    store_url: RedisDsn
    broker_url: RedisDsn
    cache_url: RedisDsn
    store_password: SecretStr
    cache_password: SecretStr
    # A store command takes under a millisecond, so a store that needs a second is hung and takes
    # the same path as a dead one (standard 05, short client timeouts; redis-py waits 5 s).
    store_connect_timeout_seconds: float = Field(default=1, gt=0)
    store_command_timeout_seconds: float = Field(default=1, gt=0)

    # The job runner (3.14). Each worker process holds one database connection (a process runs one
    # task at a time), so a worker's concurrency is also its share of the server's connections.
    # Claude's starting values until the load test (D29) sets them: `general` carries refunds, email
    # and the default queue; `critical` has its own, smaller worker so nothing can delay a settle.
    # `worker_concurrency` is also the refunds' cap (3.7 step 5): a large cancelled Show uses at
    # most these slots, never the critical worker's.
    worker_concurrency: int = Field(default=4, ge=1)
    critical_worker_concurrency: int = Field(default=2, ge=1)
    # A task not acknowledged within this time is handed to another worker. It sits above the
    # longest task time limit (`celery_app.MAX_TASK_TIME_LIMIT_SECONDS`), so a running task is never
    # handed on, and short enough that a task lost to a hard kill runs again within minutes (3.14).
    broker_visibility_timeout_seconds: int = Field(default=300, ge=1)
    # How often a worker looks for tasks that passed the visibility timeout. kombu's default sweep
    # runs every 100 s (10 s times a throttle of 10), so a killed task ran again after 93 s with a
    # 15 s timeout; this is the whole wait (the throttle is 1), measured in scratch run S2 of
    # group 15: 13 s with the timeout at 15 s.
    broker_unacked_restore_interval_seconds: int = Field(default=10, ge=1)

    # Where the client IP comes from (low-level 3): CloudFront's viewer address in production, the
    # connection everywhere else (development has no CloudFront).
    client_ip_source: ClientIpSource = "cloudfront"
    # The `Host` names the app answers (low-level 3): the site's own names and the one the
    # container's health check uses. `*` allows any, and production refuses it.
    allowed_hosts: list[str]
    # HSTS starts short (3.24): a mistake stays in browsers this long. Production sets a year
    # (`infra/settings.tf`).
    hsts_max_age_seconds: int = Field(default=300, ge=0)

    # The IP limits (3.9, the limits table's last two rows): Claude's starting values until the load
    # test (D35) and real traffic set them. The ceiling is about 50 very active Buyers on one IPv4
    # address or IPv6 /64, far above what a shared mobile address sends.
    ip_limit_per_minute: int = Field(default=3000, ge=1)
    # A real browser has the device cookie after its first answer; only a client that drops it
    # (to get a fresh budget) lands here, so clearing cookies makes its budget smaller, not new.
    no_cookie_limit_per_minute: int = Field(default=30, ge=1)
    # The route-group limits (3.9, the limits table), each per account and per device. Claude's
    # starting values until the load test (D35) and real traffic set them.
    # A person reads each page; one click a second is fast for a human, slow for a scraper.
    browse_limit_per_minute: int = Field(default=60, ge=1)
    # Its own counter: results update after each 300 ms pause in typing, so one search sends 3 to 6
    # requests; 120 is about 20 searches a minute, still slow for a scraper.
    search_limit_per_minute: int = Field(default=120, ge=1)
    # Re-read on every connect and reconnect; a phone on a weak network reconnects a few times a
    # minute.
    seat_map_limit_per_minute: int = Field(default=20, ge=1)
    # One request per move to the payment page; selecting Seats happens only in the browser. 10
    # leaves room for "Seat just taken" and trying again.
    reserve_limit_per_minute: int = Field(default=10, ge=1)
    # Twice the 10 to 50 writes a second sized in A3: above it a wave of accounts, each under its
    # own limit, is cut here (3.9, global caps only on the routes bots abuse).
    reserve_global_limit_per_second: int = Field(default=100, ge=1)
    # Starting a payment (3.9): room to retry a declined card inside the 5-minute Reservation.
    start_payment_limit_per_minute: int = Field(default=10, ge=1)
    # Every call holds a thread of the pool while Razorpay answers (3.9, the limits table).
    start_payment_global_limit_per_second: int = Field(default=50, ge=1)
    # Joining a queue (3.9): one place per account, so a repeat is a refresh or a second tab.
    queue_join_limit_per_minute: int = Field(default=10, ge=1)
    # What two app copies finish with join p95 about 300 ms (17-08, 30 Nov); above it a join waited
    # seconds for a database connection. Raised with the copies (17-11).
    queue_join_global_limit_per_second: int = Field(default=100, ge=1)
    # Asking for one's own deletion (V1.1 03): a person does it once; 5 leaves room for a double
    # click and a retry after an error. No global cap: bots gain nothing from it.
    account_deletion_limit_per_minute: int = Field(default=5, ge=1)

    @model_validator(mode="after")
    def _sentry_needs_its_dsn(self) -> Self:
        if self.use_sentry and self.sentry_dsn is None:
            raise PydanticCustomError(
                "sentry_dsn_missing",
                "CONCERT_CORE_SENTRY_DSN: required when CONCERT_CORE_USE_SENTRY is true",
            )
        return self

    @model_validator(mode="after")
    def _verify_full_needs_its_bundle(self) -> Self:
        if self.database_ssl_mode == "verify-full" and self.database_ssl_root_cert is None:
            raise PydanticCustomError(
                "database_ssl_root_cert_missing",
                "CONCERT_CORE_DATABASE_SSL_ROOT_CERT: required when "
                "CONCERT_CORE_DATABASE_SSL_MODE is verify-full",
            )
        return self


class MigrationSettings(BaseSettings):
    """The migration user, read only by `migrations/env.py`: the app never holds it (D38)."""

    model_config = SettingsConfigDict(env_prefix="CONCERT_MIGRATION_", env_ignore_empty=True)

    database_user: str
    database_password: SecretStr


@dataclass(frozen=True)
class Settings:
    """Every area's settings; each area adds its own class here."""

    core: CoreSettings
    accounts: accounts_models.AccountsSettings
    reservations: reservations_models.ReservationSettings
    payments: payments_models.PaymentsSettings
    bookings: bookings_models.BookingsSettings
    notifications: notifications_models.NotificationsSettings
    shows: shows_models.ShowsSettings
    queue: queue_models.QueueSettings


class SettingsError(Exception):
    """One or more settings are missing or malformed; `lines` names each by its variable."""

    def __init__(self, lines: list[str]) -> None:
        super().__init__("\n".join(lines))
        self.lines = lines


class ProductionCheckError(SettingsError):
    """A value has the right type but is unsafe in production."""


# Standard 08 (benavlabs): a secret under 32 characters is too weak to sign or authenticate with.
MIN_SECRET_LENGTH = 32
# The words `.env.example` and copied templates use; any secret containing one was never set.
PLACEHOLDERS = ("changethis", "changeme")


def _env_name(settings: BaseSettings, field: str) -> str:
    return f"{settings.model_config.get('env_prefix', '')}{field}".upper()


# A secret the provider issues has the provider's own length, which we cannot lengthen: only its
# empty and placeholder rules apply (09-01: Razorpay's key secret is 24 characters).
PROVIDER_ISSUED = frozenset({"CONCERT_PAYMENTS_RAZORPAY_KEY_SECRET"})


def _secret_problem(value: str, *, provider_issued: bool = False) -> str | None:
    if not value:
        return "is empty"
    if any(word in value.lower() for word in PLACEHOLDERS):
        return "is a placeholder"
    if not provider_issued and len(value) < MIN_SECRET_LENGTH:
        return f"is shorter than {MIN_SECRET_LENGTH} characters"
    return None


def _weak_secrets(areas: list[BaseSettings]) -> list[str]:
    lines: list[str] = []
    for area in areas:
        for name, value in area:
            # A map of secrets (the device cookie keys) is checked key by key, by its id.
            found = (
                {
                    f"{_env_name(area, name)} (key id {key_id})": item
                    for key_id, item in value.items()
                }
                if isinstance(value, dict)
                else {_env_name(area, name): value}
            )
            for label, secret in found.items():
                if isinstance(secret, SecretStr) and (
                    problem := _secret_problem(
                        secret.get_secret_value(), provider_issued=label in PROVIDER_ISSUED
                    )
                ):
                    lines.append(f"{label}: the secret {problem}")
    return lines


def check_production(settings: Settings, *others: BaseSettings) -> None:
    """Refuse to start in production on a known bad value, naming each setting (low-level 6).

    `others` are settings a process reads besides `Settings` (the migration user's).
    """
    if settings.core.environment is not Environment.PRODUCTION:
        return
    areas: list[BaseSettings] = [getattr(settings, item.name) for item in fields(settings)]
    lines = _weak_secrets([*areas, *others])
    if settings.core.database_user == "postgres":
        lines.append(
            "CONCERT_CORE_DATABASE_USER: the default user postgres is refused; "
            "use the app's own user"
        )
    if settings.core.database_ssl_mode != "verify-full":
        lines.append("CONCERT_CORE_DATABASE_SSL_MODE: must be verify-full in production")
    if settings.core.client_ip_source != "cloudfront":
        lines.append(
            "CONCERT_CORE_CLIENT_IP_SOURCE: must be cloudfront in production (behind CloudFront)"
        )
    if "*" in settings.core.allowed_hosts:
        lines.append("CONCERT_CORE_ALLOWED_HOSTS: * is refused in production; name each host")
    if settings.core.docs_enabled:
        lines.append("CONCERT_CORE_DOCS_ENABLED: the API docs must be off in production")
    if not settings.core.use_sentry:
        lines.append("CONCERT_CORE_USE_SENTRY: Sentry must be on in production")
    if settings.core.otlp_endpoint is None:
        lines.append(
            "CONCERT_CORE_OTLP_ENDPOINT: telemetry must be on in production "
            "(the collector's address)"
        )
    lines += _load_test_problems(settings.accounts)
    lines += _email_problems(settings.notifications)
    lines += _poster_store_problems(settings.shows)
    lines += _turnstile_problems(settings.queue)
    if lines:
        raise ProductionCheckError(lines)


# Mailpit's Compose service name: an SMTP host that names it is the local catcher.
MAILPIT_HOST = "mailpit"


def _load_test_problems(accounts: accounts_models.AccountsSettings) -> list[str]:
    """3.22: the load test's signer exists on staging only."""
    if accounts.load_test_key is None:
        return []
    return ["CONCERT_ACCOUNTS_LOAD_TEST_KEY: the load test's signing key is refused in production"]


def _email_problems(notifications: notifications_models.NotificationsSettings) -> list[str]:
    """H1 and low-level 6: production sends over STARTTLS to the real provider, with https
    links."""
    lines = []
    if notifications.smtp_plain:
        lines.append(
            "CONCERT_NOTIFICATIONS_SMTP_PLAIN: plain SMTP is for Mailpit only; "
            "production uses STARTTLS"
        )
    if MAILPIT_HOST in notifications.smtp_host.lower():
        lines.append("CONCERT_NOTIFICATIONS_SMTP_HOST: points at Mailpit, the local email catcher")
    if notifications.public_base_url.scheme != "https":
        lines.append("CONCERT_NOTIFICATIONS_PUBLIC_BASE_URL: must be https in production")
    return lines


def _poster_store_problems(shows: shows_models.ShowsSettings) -> list[str]:
    """S2: production reaches S3 itself with the server's role, never a local store or a key that
    would live in a file."""
    lines = []
    if shows.posters_endpoint_url is not None:
        lines.append(
            "CONCERT_SHOWS_POSTERS_ENDPOINT_URL: production uses AWS itself; the endpoint must be "
            "empty"
        )
    if shows.posters_access_key_id is not None:
        lines.append(
            "CONCERT_SHOWS_POSTERS_ACCESS_KEY_ID: production uses the server's role; the keys must "
            "be empty"
        )
    if shows.posters_public_base_url.scheme != "https":
        lines.append("CONCERT_SHOWS_POSTERS_PUBLIC_BASE_URL: must be https in production")
    return lines


def _turnstile_problems(queue: queue_models.QueueSettings) -> list[str]:
    """Development's values are refused. Cloudflare's published test secrets are long enough to
    pass the secret rule, and one of them passes every token; with the test keys' hostname every
    real token would be refused; the secret travels in the call, so it needs https."""
    lines = []
    if queue.turnstile_secret_key.get_secret_value() in queue_models.TURNSTILE_TEST_SECRETS:
        lines.append(
            "CONCERT_QUEUE_TURNSTILE_SECRET_KEY: Cloudflare's test secrets are refused in "
            "production"
        )
    if queue.turnstile_hostname == "example.com":
        lines.append(
            "CONCERT_QUEUE_TURNSTILE_HOSTNAME: example.com is the test keys' answer; name the "
            "site's own host"
        )
    if not queue.turnstile_url.startswith("https://"):
        lines.append("CONCERT_QUEUE_TURNSTILE_URL: must be https in production")
    return lines


def _describe(error: ValidationError, prefix: str) -> list[str]:
    # The input value is left out on purpose: it may be a secret (low-level 10, C6).
    lines = []
    for item in error.errors(include_input=False, include_url=False):
        if item["loc"]:
            name = prefix + "__".join(str(part) for part in item["loc"]).upper()
            lines.append(f"{name}: {item['msg']}")
        else:
            # A rule over several fields; its message names the variables itself.
            lines.append(item["msg"])
    return lines


def load_settings() -> Settings:
    """Read every settings class from the environment, or raise naming every bad variable.

    Every class is read before raising, so one start names every bad variable of every area.
    """
    lines: list[str] = []
    core = _read(CoreSettings, lines)
    accounts = _read(accounts_models.AccountsSettings, lines)
    reservations = _read(reservations_models.ReservationSettings, lines)
    payments = _read(payments_models.PaymentsSettings, lines)
    bookings = _read(bookings_models.BookingsSettings, lines)
    notifications = _read(notifications_models.NotificationsSettings, lines)
    shows = _read(shows_models.ShowsSettings, lines)
    queue = _read(queue_models.QueueSettings, lines)
    if (
        core is None
        or accounts is None
        or reservations is None
        or payments is None
        or bookings is None
        or notifications is None
        or shows is None
        or queue is None
    ):
        raise SettingsError(lines)
    return Settings(
        core=core,
        accounts=accounts,
        reservations=reservations,
        payments=payments,
        bookings=bookings,
        notifications=notifications,
        shows=shows,
        queue=queue,
    )


def _read[T: BaseSettings](area: type[T], lines: list[str]) -> T | None:
    try:
        return area()
    except ValidationError as error:
        lines += _describe(error, area.model_config.get("env_prefix", ""))
        return None


def load_migration_settings() -> MigrationSettings:
    try:
        return MigrationSettings()
    except ValidationError as error:
        raise SettingsError(_describe(error, "CONCERT_MIGRATION_")) from error
