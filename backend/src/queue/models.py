"""The queue area's models, error codes and settings (low-level 4: few, big files). It grows with
its tickets: 12-01 has the CAPTCHA check, 12-02 the pass, 12-03 the join."""

import re
from enum import StrEnum
from typing import Self

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    SecretStr,
    StrictBool,
    field_validator,
    model_validator,
)
from pydantic_core import PydanticCustomError
from pydantic_settings import BaseSettings, SettingsConfigDict

from src.core.models import ResponseModel

# Cloudflare's published test secrets (always passes, always fails, token already spent). Anyone
# can use them, so production refuses them; their answers carry no `action`.
TURNSTILE_TEST_SECRETS = frozenset(f"{digit}x0000000000000000000000000000000AA" for digit in "123")


# A pass's parts are separated by `.`, so the key id has none.
PASS_KEY_ID = re.compile(r"[A-Za-z0-9_-]{1,32}")


class ErrorCode(StrEnum):
    # A CAPTCHA token Turnstile refuses: wrong, missing, used or old (low-level 5).
    CAPTCHA_FAILED = "CAPTCHA_FAILED"
    # The Show does not use the queue, or its countdown has not started (3.8).
    QUEUE_NOT_ENABLED = "QUEUE_NOT_ENABLED"
    QUEUE_NOT_OPEN = "QUEUE_NOT_OPEN"
    # More accounts on one device cookie than one Show allows (3.9).
    DEVICE_LIMIT_REACHED = "DEVICE_LIMIT_REACHED"
    # The account is neither waiting nor inside this Show's queue: join it (again).
    QUEUE_ENTRY_NOT_FOUND = "QUEUE_ENTRY_NOT_FOUND"


class QueueEntry(ResponseModel):
    """A Buyer's place in a Show's queue; 1 is next."""

    place: int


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
    # The queue pass (3.8; 3.24 D20): signed with the key named by the signing id and checked with
    # any key listed, so a rotation overlaps (`docs/runbooks/rotate-queue-pass-key.md`).
    pass_signing_key_id: str
    pass_keys: dict[str, SecretStr] = Field(min_length=1)
    # 3.8: a let-in Buyer has 5 minutes.
    pass_life_seconds: int = Field(default=300, ge=1)
    # 3.8: how many Buyers of one Show may hold a pass at once; the load test sets the real number.
    space_inside: int = Field(default=1000, ge=1)
    # 3.8: a closed tab or a lost connection keeps its place this long.
    away_grace_seconds: int = Field(default=120, ge=1)
    # 3.11: after the kept store comes back empty, the queue waits this long for Buyers to join
    # again before it gives them random places.
    raffle_wait_seconds: int = Field(default=120, ge=1)
    # 3.8: the countdown page opens 30 minutes before booking does, and joining with it.
    countdown_seconds: int = Field(default=1800, ge=1)
    # 3.9: two people may share a laptop; a third account on one device cookie is refused for the
    # Show.
    device_accounts_per_show: int = Field(default=2, ge=1)

    @field_validator("pass_keys")
    @classmethod
    def _dot_free_key_ids(cls, keys: dict[str, SecretStr]) -> dict[str, SecretStr]:
        for key_id in keys:
            if not PASS_KEY_ID.fullmatch(key_id):
                raise ValueError(f"key id {key_id!r} must be 1 to 32 letters, digits, - or _")
        return keys

    @model_validator(mode="after")
    def _the_signing_key_is_one_of_the_keys(self) -> Self:
        if self.pass_signing_key_id not in self.pass_keys:
            raise PydanticCustomError(
                "pass_signing_key_missing",
                "CONCERT_QUEUE_PASS_SIGNING_KEY_ID: signing key id "
                f"{self.pass_signing_key_id} is not one of the keys in CONCERT_QUEUE_PASS_KEYS",
            )
        return self
