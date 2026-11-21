"""The accounts area's settings, models and errors (low-level 4: few, big files)."""

from pydantic import BaseModel, Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


class AccountsSettings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="CONCERT_ACCOUNTS_", env_ignore_empty=True)

    # Backend only, checked at start (3.22, P102); the production check's secret rule covers it.
    clerk_secret_key: SecretStr
    # Clerk's Backend API (its SDK's own default); tests point it at the hung and dead fixtures.
    clerk_api_url: str = "https://api.clerk.com/v1"
    # Low-level 5, Clerk's row: the starting value until the first runs measure Clerk's p99.
    clerk_timeout_ms: int = Field(default=5000, ge=1)


class ClerkUser(BaseModel):
    """Only the fields of Clerk's user we use (standard 04, Data from other APIs)."""

    id: str
    email: str | None
    name: str | None


class ClerkUnavailableError(Exception):
    """Clerk could not answer now: down, hung, busy (429) or failing (5xx)."""


class ClerkUserMissingError(Exception):
    """Clerk has no user with this ID (404)."""
