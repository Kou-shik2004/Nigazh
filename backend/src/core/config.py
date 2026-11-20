"""Core settings, read once at start and passed to `create_app` (low-level 6, 06-config.md)."""

from dataclasses import dataclass, fields
from enum import StrEnum

from pydantic import Field, SecretStr, ValidationError
from pydantic_settings import BaseSettings, SettingsConfigDict


class Environment(StrEnum):
    DEVELOPMENT = "development"
    TEST = "test"
    STAGING = "staging"
    PRODUCTION = "production"


class CoreSettings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="CONCERT_CORE_", env_nested_delimiter="__")

    environment: Environment
    # The commit SHA the image was built from (standard 09, release on every signal).
    release: str
    port: int = 8000
    # Off unless the environment turns it on: the safe production value (standard 08).
    docs_enabled: bool = False
    # AnyIO's default; blocking clients (Razorpay, S3, Celery sends) each hold a thread (D28).
    thread_pool_size: int = Field(default=40, ge=1)


@dataclass(frozen=True)
class Settings:
    """Every area's settings; each area adds its own class here."""

    core: CoreSettings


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


def _secret_problem(value: str) -> str | None:
    if not value:
        return "is empty"
    if any(word in value.lower() for word in PLACEHOLDERS):
        return "is a placeholder"
    if len(value) < MIN_SECRET_LENGTH:
        return f"is shorter than {MIN_SECRET_LENGTH} characters"
    return None


def check_production(settings: Settings) -> None:
    """Refuse to start in production on a known bad value, naming each setting (low-level 6)."""
    if settings.core.environment is not Environment.PRODUCTION:
        return
    lines: list[str] = []
    for item in fields(settings):
        area: BaseSettings = getattr(settings, item.name)
        for name, value in area:
            if not isinstance(value, SecretStr):
                continue
            if problem := _secret_problem(value.get_secret_value()):
                lines.append(f"{_env_name(area, name)}: the secret {problem}")
    if settings.core.docs_enabled:
        lines.append("CONCERT_CORE_DOCS_ENABLED: the API docs must be off in production")
    if lines:
        raise ProductionCheckError(lines)


def _describe(error: ValidationError, prefix: str) -> list[str]:
    # The input value is left out on purpose: it may be a secret (low-level 10, C6).
    return [
        f"{prefix}{'__'.join(str(part) for part in item['loc']).upper()}: {item['msg']}"
        for item in error.errors(include_input=False, include_url=False)
    ]


def load_settings() -> Settings:
    """Read every settings class from the environment, or raise naming every bad variable."""
    try:
        core = CoreSettings()
    except ValidationError as error:
        raise SettingsError(_describe(error, "CONCERT_CORE_")) from error
    return Settings(core=core)
