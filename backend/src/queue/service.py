"""The CAPTCHA check the queue join and the odd-behaviour check share (3.8; low-level 5), and the
queue pass (3.8)."""

import base64
import hashlib
import hmac
import secrets
import time
from uuid import UUID

import structlog

from src.core import errors, telemetry
from src.queue import client as turnstile_client
from src.queue import models as queue_models

log = structlog.get_logger(__name__)

# Turnstile's documented longest token.
MAX_TOKEN_CHARS = 2048


async def check_captcha(
    turnstile: turnstile_client.Turnstile, *, token: str | None, action: str, remote_ip: str
) -> queue_models.CaptchaResult:
    """Passed, or skipped when Turnstile cannot be reached; a token that is not good raises
    `CAPTCHA_FAILED`. A refusal and a skip are security events (low-level 7).

    `action` is the widget's, so a token solved for one step cannot be used on another.
    """
    if not token or len(token) > MAX_TOKEN_CHARS:
        raise _refused("no_token" if not token else "token_too_long")
    try:
        answer = await turnstile.siteverify(token, remote_ip)
    except queue_models.TurnstileUnavailableError as error:
        log.warning("captcha_skipped", action=action, reason=str(error))
        telemetry.count_degraded("captcha_skipped")
        return queue_models.CaptchaResult.SKIPPED
    if not answer.success:
        raise _refused(",".join(answer.error_codes), action)
    if answer.hostname != turnstile.hostname:
        raise _refused("hostname", action)
    # A test secret's answer carries no `action`, so only its absence is let through; production
    # refuses those secrets.
    if answer.action != action and not (turnstile.has_test_secret and answer.action is None):
        raise _refused("action", action)
    return queue_models.CaptchaResult.PASSED


def _refused(reason: str, action: str | None = None) -> errors.BadRequestError:
    log.warning("captcha_refused", action=action, reason=reason)
    return errors.BadRequestError(
        queue_models.ErrorCode.CAPTCHA_FAILED, "The check that you are a person failed. Try again."
    )


# Key id, pass id, account, Show, let-in time, end time and signature.
PASS_PARTS = 7


class QueuePasses:
    """The signed queue pass:
    `<key id>.<pass id>.<account id>.<show id>.<let-in ms>.<end ms>.<signature>`.

    HMAC-SHA256 over the first six parts, base64url without padding. Checking it reads no store, so
    a pass still holds after the store restarts (3.11). Built once from the settings, like a client.
    """

    def __init__(self, settings: queue_models.QueueSettings) -> None:
        self.signing_key_id = settings.pass_signing_key_id
        self.keys = {
            key_id: key.get_secret_value().encode() for key_id, key in settings.pass_keys.items()
        }
        self.life_seconds = settings.pass_life_seconds

    def _signature(self, key_id: str, body: str) -> str:
        digest = hmac.new(self.keys[key_id], body.encode(), hashlib.sha256).digest()
        return base64.urlsafe_b64encode(digest).rstrip(b"=").decode()

    def value_for(
        self, pass_id: UUID, account_id: UUID, show_id: UUID, let_in_ms: int, ends_ms: int
    ) -> str:
        key_id = self.signing_key_id
        body = f"{key_id}.{pass_id}.{account_id}.{show_id}.{let_in_ms}.{ends_ms}"
        return f"{body}.{self._signature(key_id, body)}"

    def issue(self, *, account_id: UUID, show_id: UUID) -> str:
        """A pass that starts now. Its id comes from `secrets` (low-level 10 H5, C10)."""
        pass_id = UUID(bytes=secrets.token_bytes(16), version=4)
        let_in_ms = int(time.time() * 1000)
        ends_ms = let_in_ms + self.life_seconds * 1000
        return self.value_for(pass_id, account_id, show_id, let_in_ms, ends_ms)

    def valid(self, value: str | None, *, account_id: UUID, show_id: UUID) -> bool:
        """Whether this is our pass for this account and Show that has not reached its end.

        The signature is checked first, with `hmac.compare_digest` on bytes (it raises on a `str`
        that is not ASCII), so every part read after it is one we wrote.
        """
        parts = (value or "").split(".")
        if len(parts) != PASS_PARTS or parts[0] not in self.keys:
            return False
        body, signature = ".".join(parts[:-1]), parts[-1]
        expected = self._signature(parts[0], body)
        if not hmac.compare_digest(signature.encode(), expected.encode()):
            return False
        _, _, account, show, _, ends_ms, _ = parts
        return (
            account == str(account_id)
            and show == str(show_id)
            and time.time() * 1000 < int(ends_ms)
        )
