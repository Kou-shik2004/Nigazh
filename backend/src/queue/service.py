"""The CAPTCHA check the queue join and the odd-behaviour check share (3.8; low-level 5)."""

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
