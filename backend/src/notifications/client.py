"""The one email client (3.20, standard 06 Email): Python's own `smtplib` over SMTP, to Brevo's
relay in production and Mailpit locally (3.26), so the same sending code runs in every test.

Services hand it an email's content and a recipient; nothing else in the app imports `smtplib`.
It is synchronous: only the send task calls it, in a worker's pool child (3.14 job 5). What it
answers, read from scratch runs against Mailpit 1.34 (27 Nov):

- A temporary refusal (any 4xx reply, at login, sender or recipient) and a connection that fails,
  times out or cannot start TLS are `EmailUnavailable`: the task retries them.
- A permanent refusal (a 5xx reply) is `EmailRefused`: not retried (3.20).

A recipient refusal comes as `SMTPRecipientsRefused` with its codes only in `.recipients`, and a
login refusal as `SMTPAuthenticationError` even for a 4xx (hermes-agent #144106), so the reply's
code decides, never the exception's type.
"""

import smtplib
import ssl
import time
from email.headerregistry import Address
from email.message import EmailMessage

import structlog
from opentelemetry import trace

from src.core import telemetry
from src.notifications import emails
from src.notifications import models as notifications_models

log = structlog.get_logger(__name__)
tracer = trace.get_tracer("concert")


class EmailClient:
    def __init__(
        self,
        settings: notifications_models.NotificationsSettings,
        renderer: emails.Renderer,
    ) -> None:
        self.host = settings.smtp_host
        self.port = settings.smtp_port
        self.timeout = settings.smtp_timeout_seconds
        self.plain = settings.smtp_plain
        self._user = settings.smtp_user
        self._password = settings.smtp_password.get_secret_value()
        self.sender = Address(display_name=settings.sender_name, addr_spec=settings.sender_address)
        self.renderer = renderer
        # H1: the system's trusted certificates and a host name check; no setting turns it off.
        self._tls = ssl.create_default_context()

    def send(self, content: emails.Content, *, to: emails.Recipient) -> None:
        """Render `content`, then send it to `to`: one span and one point of the outside call
        metric per send (low-level 7). The address never reaches a span or a log line (C6)."""
        rendered = self.renderer.render(content)
        message = emails.compose(
            rendered, sender=self.sender, to=to, attachments=content.attachments()
        )
        outcome: telemetry.CallOutcome = "error"
        started = time.perf_counter()
        with tracer.start_as_current_span("smtp send") as span:
            span.set_attribute("email.kind", content.kind.value)
            try:
                self._deliver(message)
                outcome = "ok"
            except notifications_models.EmailUnavailable:
                outcome = "unavailable"
                raise
            finally:
                seconds = time.perf_counter() - started
                telemetry.record_outside_call("smtp", outcome, seconds)
                (log.info if outcome == "ok" else log.warning)(
                    "smtp_call", kind=content.kind.value, outcome=outcome, seconds=round(seconds, 3)
                )

    def _deliver(self, message: EmailMessage) -> None:
        try:
            with smtplib.SMTP(self.host, self.port, timeout=self.timeout) as smtp:
                if not self.plain:
                    # Raises when the server offers no STARTTLS: never a fall back to plain text.
                    smtp.starttls(context=self._tls)
                smtp.login(self._user, self._password)
                smtp.send_message(message)
        except smtplib.SMTPRecipientsRefused as error:
            # One recipient per email, so one code.
            [(code, _)] = error.recipients.values()
            raise _refusal(code) from error
        except smtplib.SMTPResponseException as error:
            raise _refusal(error.smtp_code) from error
        except OSError as error:
            # Refused, unreachable, a timeout, a lost connection, a TLS start that failed (a
            # certificate we do not trust included) or a server with no STARTTLS: `smtplib`'s
            # own errors are `OSError`s too. The type's name only: its text can hold the host.
            raise notifications_models.EmailUnavailable(type(error).__name__) from error


# RFC 5321 4.2.1: a reply that starts with 4 is a temporary refusal, with 5 a permanent one.
_TEMPORARY = range(400, 500)


def _refusal(code: int) -> Exception:
    if code in _TEMPORARY:
        return notifications_models.EmailUnavailable(f"SMTP {code}", code=code)
    return notifications_models.EmailRefused(f"SMTP {code}", code=code)


def build_client(settings: notifications_models.NotificationsSettings) -> EmailClient:
    """Built once per process that sends (a worker's pool child, `src/worker.py`). It opens no
    connection: each send opens its own, so nothing is held between emails."""
    return EmailClient(settings, emails.Renderer(str(settings.public_base_url)))


def log_ready(client: EmailClient) -> None:
    """The start-up line of D26, read back from the built client, never the password."""
    log.info(
        "email_client_ready",
        smtp_host=client.host,
        smtp_port=client.port,
        tls="none" if client.plain else "starttls",
        timeout_seconds=client.timeout,
        sender=client.sender.addr_spec,
        public_base_url=client.renderer.base_url,
    )
