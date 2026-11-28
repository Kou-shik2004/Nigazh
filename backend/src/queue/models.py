"""The queue area's models, error codes and settings (low-level 4: few, big files). It grows with
its tickets: 12-01 has the CAPTCHA check."""

from enum import StrEnum

from pydantic import BaseModel, ConfigDict, Field, SecretStr, StrictBool
from pydantic_settings import BaseSettings, SettingsConfigDict

# Cloudflare's published test secrets (always passes, always fails, token already spent). Anyone
# can use them, so production refuses them; their answers carry no `action`.
TURNSTILE_TEST_SECRETS = frozenset(f"{digit}x0000000000000000000000000000000AA" for digit in "123")


class ErrorCode(StrEnum):
    # A CAPTCHA token Turnstile refuses: wrong, missing, used or old (low-level 5).
    CAPTCHA_FAILED = "CAPTCHA_FAILED"


class CaptchaResult(StrEnum):
    """What a check that does not refuse answers; a refusal is the `CAPTCHA_FAILED` error."""

    PASSED = "passed"
    # The provider could not be reached, so the Buyer goes on without the check (3.13).
    SKIPPED = "skipped"


class SiteverifyAnswer(BaseModel):
    """The fields of Turnstile's answer we use (standard 04, Data from other APIs)."""

    model_config = ConfigDict(frozen=True)

    success: StrictBool
    hostname: str | None = None
    action: str | None = None
    error_codes: list[str] = Field(default=[], alias="error-codes")


class TurnstileUnavailableError(Exception):
    """A timeout, a lost connection, a 5xx, a 429 or `internal-error` (low-level 5)."""


class TurnstileAnswerError(Exception):
    """An answer that is our own fault (a wrong secret, a bad request) or one we cannot read: a
    bug, answered by the 500 path. Its message never holds the secret or the token."""


class QueueSettings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="CONCERT_QUEUE_", env_ignore_empty=True)

    # The widget's secret (3.24 D20); development uses Cloudflare's always-pass test secret.
    turnstile_secret_key: SecretStr
    # Tests point it at the hung and dead fixtures.
    turnstile_url: str = "https://challenges.cloudflare.com/turnstile/v0/siteverify"
    # The site's host, compared with the answer's (low-level 5); a test secret answers
    # `example.com`.
    turnstile_hostname: str
    # Low-level 5, the Turnstile row (D25): the Buyer is waiting. The second is for the whole call.
    turnstile_connect_timeout_seconds: float = Field(default=1, gt=0)
    turnstile_timeout_seconds: float = Field(default=2, gt=0)
