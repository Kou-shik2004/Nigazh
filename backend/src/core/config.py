from typing import Literal

from pydantic import BaseModel, RedisDsn, SecretStr, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict
from sqlalchemy import URL

# A secret shorter than this is guessable by brute force; 32 hex characters are 128 bits (OWASP).
MIN_SECRET_LENGTH = 32
# Words that mark a value copied from `.env.example` or a template.
PLACEHOLDER_MARKERS = ("dev-", "change", "placeholder", "example", "todo")
# Default superuser names: an app that connects as one has no privilege separation (low-level 1).
DEFAULT_DB_USERS = ("postgres", "root", "admin")


class DatabaseSettings(BaseModel):
    """The database and its three users (low-level 1): the master only creates them."""

    host: str
    port: int
    name: str
    master_user: str
    master_password: SecretStr
    migration_user: str
    migration_password: SecretStr
    app_user: str
    app_password: SecretStr
    readonly_user: str
    readonly_password: SecretStr
    # Pool and timeouts. Starting values; ticket 38 sets them from the load test.
    pool_size: int = 10
    max_overflow: int = 5
    pool_timeout_seconds: float = 5
    connect_timeout_seconds: float = 3
    # A runaway query stops on the server, not only in the app (standard 05, Timeouts).
    statement_timeout_ms: int = 5000
    idle_in_transaction_timeout_ms: int = 10000

    def url(
        self,
        role: Literal["master", "migration", "app", "readonly"],
        *,
        driver: Literal["asyncpg", "psycopg"],
    ) -> URL:
        """Built with `URL.create`: a password with `@`, `:` or `/` is escaped, never pasted in."""
        return URL.create(
            f"postgresql+{driver}",
            username=getattr(self, f"{role}_user"),
            password=getattr(self, f"{role}_password").get_secret_value(),
            host=self.host,
            port=self.port,
            database=self.name,
        )


class CoreSettings(BaseSettings):
    """Settings of the shared core. Areas add their own class later (`CONCERT_<AREA>_<NAME>`)."""

    model_config = SettingsConfigDict(
        env_prefix="CONCERT_CORE_",
        env_nested_delimiter="__",
        env_file=".env",
        extra="ignore",
    )

    environment: Literal["development", "test", "staging", "production"]
    release: str
    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR"]
    log_format: Literal["console", "json"]
    db: DatabaseSettings
    store_url: RedisDsn
    broker_url: RedisDsn
    cache_url: RedisDsn
    allowed_hosts: list[str]
    client_ip_source: Literal["connection", "cloudfront"]
    api_docs_enabled: bool
    # AnyIO's default; Razorpay calls hold a thread each, the load test sets the real value (D28).
    thread_pool_size: int = 40
    # Starting values for the load test (D25, D39): a store or health answer slower than this is a
    # failure.
    store_connect_timeout_seconds: float = 1
    store_command_timeout_seconds: float = 2
    health_check_timeout_seconds: float = 1
    # No database answer within this at start-up stops the app with a clear log line (D39).
    startup_database_timeout_seconds: float = 5

    @model_validator(mode="after")
    def _production_check(self) -> CoreSettings:
        """Refuses to start in production on an unsafe value, naming every setting at fault."""
        if self.environment != "production":
            return self
        problems = [f"{name}: {reason}" for name, reason in self._secret_problems()]
        problems += [f"{name}: {reason}" for name, reason in self._other_problems()]
        if problems:
            raise ValueError("production check failed: " + "; ".join(problems))
        return self

    def _secret_problems(self) -> list[tuple[str, str]]:
        secrets = {
            "CONCERT_CORE_DB__MASTER_PASSWORD": self.db.master_password.get_secret_value(),
            "CONCERT_CORE_DB__MIGRATION_PASSWORD": self.db.migration_password.get_secret_value(),
            "CONCERT_CORE_DB__APP_PASSWORD": self.db.app_password.get_secret_value(),
            "CONCERT_CORE_DB__READONLY_PASSWORD": self.db.readonly_password.get_secret_value(),
            "CONCERT_CORE_STORE_URL": self.store_url.password or "",
            "CONCERT_CORE_BROKER_URL": self.broker_url.password or "",
            "CONCERT_CORE_CACHE_URL": self.cache_url.password or "",
        }
        problems = []
        for name, value in secrets.items():
            if not value:
                problems.append((name, "the secret is empty"))
            elif any(marker in value.lower() for marker in PLACEHOLDER_MARKERS):
                problems.append((name, "the secret is a placeholder"))
            elif len(value) < MIN_SECRET_LENGTH:
                problems.append((name, f"the secret is under {MIN_SECRET_LENGTH} characters"))
        return problems

    def _other_problems(self) -> list[tuple[str, str]]:
        problems = []
        users = {
            "CONCERT_CORE_DB__MIGRATION_USER": self.db.migration_user,
            "CONCERT_CORE_DB__APP_USER": self.db.app_user,
            "CONCERT_CORE_DB__READONLY_USER": self.db.readonly_user,
        }
        for name, user in users.items():
            if user in DEFAULT_DB_USERS:
                problems.append((name, "a default database user"))
        if self.db.app_user in (self.db.master_user, self.db.migration_user):
            problems.append(
                ("CONCERT_CORE_DB__APP_USER", "the app must not use the master or migration user")
            )
        if self.api_docs_enabled:
            problems.append(("CONCERT_CORE_API_DOCS_ENABLED", "the API docs must be off"))
        if self.client_ip_source != "cloudfront":
            problems.append(
                (
                    "CONCERT_CORE_CLIENT_IP_SOURCE",
                    "the client IP must be read from CloudFront-Viewer-Address",
                )
            )
        if "*" in self.allowed_hosts:
            problems.append(("CONCERT_CORE_ALLOWED_HOSTS", "allowed hosts must not be *"))
        return problems
