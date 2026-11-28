"""Turnstile's siteverify (low-level 3, 5; D25): one `httpx.AsyncClient` per app copy, no retry
and no breaker, as an unreachable provider only means joining without the check."""

import asyncio
import time
from http import HTTPStatus

import httpx
import structlog
from opentelemetry.instrumentation.httpx import HTTPXClientInstrumentor
from pydantic import ValidationError

from src.core import telemetry
from src.queue import models as queue_models

log = structlog.get_logger(__name__)

# Real answers are under 300 bytes; this is far above one and small enough to hold (standard 04).
MAX_ANSWER_BYTES = 16 * 1024
# The codes that say the token is no good. Any other code but `internal-error` is our own fault.
TOKEN_REFUSALS = frozenset(
    {"missing-input-response", "invalid-input-response", "timeout-or-duplicate"}
)


class Turnstile:
    def __init__(self, settings: queue_models.QueueSettings, http: httpx.AsyncClient) -> None:
        self.http = http
        self.url = settings.turnstile_url
        self.hostname = settings.turnstile_hostname
        self.total_timeout_seconds = settings.turnstile_timeout_seconds
        self._secret = settings.turnstile_secret_key
        self.has_test_secret = (
            settings.turnstile_secret_key.get_secret_value() in queue_models.TURNSTILE_TEST_SECRETS
        )

    async def siteverify(self, token: str, remote_ip: str | None) -> queue_models.SiteverifyAnswer:
        """Turnstile's answer about the token: good, or refused for the token's own fault.

        One point in `concert.outside_call.duration` with how the call ended.
        """
        started = time.perf_counter()
        outcome: telemetry.CallOutcome = "error"
        try:
            answer = await self._ask(token, remote_ip)
            outcome = "ok"
        except queue_models.TurnstileUnavailableError:
            outcome = "unavailable"
            raise
        finally:
            telemetry.record_outside_call("turnstile", outcome, time.perf_counter() - started)
        return answer

    async def _ask(self, token: str, remote_ip: str | None) -> queue_models.SiteverifyAnswer:
        try:
            # httpx's timeouts are for each connect, read and write; this one is for them all, so
            # an answer that trickles in cannot hold the Buyer longer.
            async with asyncio.timeout(self.total_timeout_seconds):
                status, body = await self._post(token, remote_ip)
        except (httpx.TransportError, TimeoutError) as error:
            # The type only: a message could repeat what was sent.
            raise queue_models.TurnstileUnavailableError(type(error).__name__) from None
        # A 4xx has the same shape (a wrong secret answers 400), so the codes decide.
        try:
            answer = queue_models.SiteverifyAnswer.model_validate_json(body)
        except ValidationError:
            raise queue_models.TurnstileAnswerError(f"unreadable answer, status {status}") from None
        if answer.success and status == HTTPStatus.OK:
            return answer
        if "internal-error" in answer.error_codes:
            raise queue_models.TurnstileUnavailableError("internal-error")
        if answer.error_codes and TOKEN_REFUSALS.issuperset(answer.error_codes):
            return answer
        raise queue_models.TurnstileAnswerError(
            f"status {status}, error codes {answer.error_codes}"
        )

    async def _post(self, token: str, remote_ip: str | None) -> tuple[int, bytes]:
        body = bytearray()
        # The secret is read here, in the call, and kept in no variable of its own.
        # The address is left out when the connection has none (a unix socket).
        form = {"response": token} | ({"remoteip": remote_ip} if remote_ip else {})
        async with self.http.stream(
            "POST", self.url, data={"secret": self._secret.get_secret_value()} | form
        ) as response:
            # Before the body is read: an outage's error page may be any size, and it is still an
            # outage.
            status = response.status_code
            if status == HTTPStatus.TOO_MANY_REQUESTS or status >= HTTPStatus.INTERNAL_SERVER_ERROR:
                raise queue_models.TurnstileUnavailableError(str(status))
            async for chunk in response.aiter_bytes():
                body += chunk
                if len(body) > MAX_ANSWER_BYTES:
                    raise queue_models.TurnstileAnswerError("the answer is too large")
        return response.status_code, bytes(body)

    async def aclose(self) -> None:
        await self.http.aclose()


def build_client(settings: queue_models.QueueSettings) -> Turnstile:
    """The lifespan closes it with `aclose`."""
    http = httpx.AsyncClient(
        timeout=httpx.Timeout(
            settings.turnstile_timeout_seconds,
            connect=settings.turnstile_connect_timeout_seconds,
        )
    )
    HTTPXClientInstrumentor.instrument_client(http)
    return Turnstile(settings, http)


def log_ready(client: Turnstile) -> None:
    """The start-up line of D26, read back from the client, never the secret."""
    log.info(
        "turnstile_ready",
        url=client.url,
        hostname=client.hostname,
        connect_timeout_seconds=client.http.timeout.connect,
        total_timeout_seconds=client.total_timeout_seconds,
    )
