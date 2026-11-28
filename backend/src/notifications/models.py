"""Notifications: the email settings, the kinds of email and the email client's errors (3.20)."""

import re
from enum import StrEnum

from pydantic import Field, HttpUrl, SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

# An address for the envelope and the From header: one `@`, no space and no line break. The
# provider checks the rest; this only stops a value that cannot be an address at start.
_ADDRESS = re.compile(r"[^@\s]+@[^@\s]+\.[^@\s]+")


class EmailKind(StrEnum):
    """The emails this app sends (3.20). The date change email comes with job 10 (B12)."""

    TICKET = "ticket"
    ORGANIZER_DECISION = "organizer_decision"
    REMINDER = "reminder"
    # A Booking's refund is done (3.7 step 3).
    REFUND = "refund"
    # A late payment's money, never taken, is on its way back (3.7 step 7). Its subject is the
    # payment: there is no Booking.
    MONEY_RETURNING = "money_returning"
    # A refund refused after its retries is with the Admin (3.7 step 4).
    REFUND_DELAYED = "refund_delayed"
    # The Show's date or time changed after booking opened (3.12 job 10, 3.19).
    SCHEDULE_CHANGE = "schedule_change"
    # A cancelled Show's second refund of a payment, the rest after a ticket-price refund, is done
    # (3.7 step 1, 13-14).
    REFUND_TOP_UP = "refund_top_up"


# Who goes first near the daily cap (3.20): 1 ticket; 2 refund, date change, the Organizer's
# decision; 3 reminder.
PRIORITY: dict[EmailKind, int] = {
    EmailKind.TICKET: 1,
    EmailKind.ORGANIZER_DECISION: 2,
    EmailKind.REFUND: 2,
    EmailKind.REFUND_TOP_UP: 2,
    EmailKind.MONEY_RETURNING: 2,
    EmailKind.REFUND_DELAYED: 2,
    EmailKind.SCHEDULE_CHANGE: 2,
    EmailKind.REMINDER: 3,
}

# The tasks, sent by name (3.14 jobs 5 and 6); every `notifications.*` task runs on the `email`
# queue (`core/celery_app.py`). `QUEUE_EMAIL` claims one row after its write and sends job 5.
QUEUE_EMAIL = "notifications.queue_email"
SEND_EMAIL = "notifications.send_email"
FIND_UNSENT = "notifications.find_unsent"
FIND_UNSENT_EVERY_SECONDS = 60
# Job 8, the reminder finder (3.12): every 15 minutes.
FIND_REMINDERS = "notifications.find_reminders"
FIND_REMINDERS_EVERY_SECONDS = 15 * 60


class EmailStatus(StrEnum):
    """Standard 06, "A side effect that must happen once": `ready` until claimed, `sending` while
    a send task holds it, then `sent`, `failed` or `cancelled` (migration 0017)."""

    READY = "ready"
    SENDING = "sending"
    SENT = "sent"
    FAILED = "failed"
    CANCELLED = "cancelled"


class FailureReason(StrEnum):
    # `failed`: a round of tries ended on temporary errors; the finder takes it again.
    UNAVAILABLE = "unavailable"
    # `failed`: the server refused it for good (an SMTP 5xx), never sent again (3.20).
    REFUSED = "refused"
    # `cancelled`: the person has no address any more (a deleted account, job 11).
    NO_ADDRESS = "no_address"
    # `cancelled`: what the email says is no longer true (a profile waiting on a new decision).
    NO_LONGER_APPLIES = "no_longer_applies"


class NotificationsSettings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="CONCERT_NOTIFICATIONS_", env_ignore_empty=True)

    # Brevo's SMTP relay in production (`smtp-relay.brevo.com`, 587, STARTTLS), Mailpit locally
    # (3.20, 3.26). The login and the SMTP key are required at start (3.24 D20); Mailpit accepts
    # any (its `MP_SMTP_AUTH_ACCEPT_ANY`), so the same login runs in every environment.
    smtp_host: str = Field(min_length=1)
    smtp_port: int = Field(default=587, ge=1, le=65535)
    smtp_user: str = Field(min_length=1)
    smtp_password: SecretStr = Field(min_length=1)
    # Only for Mailpit, which has no certificate: the production check refuses it (H1).
    smtp_plain: bool = False
    # One timeout for the connection and each command (smtplib's own). Well under the send task's
    # 30 s limit (3.14), so a hung server fails the try and the retry still has room.
    smtp_timeout_seconds: float = Field(default=10.0, gt=0, lt=30)
    # Standard 06: the sender is a setting, so staging can send as itself.
    sender_name: str = Field(min_length=1)
    sender_address: str
    # Every link in an email is absolute, from here (low-level 2): the browser app's address.
    public_base_url: HttpUrl
    # 3.20: Brevo's free plan sends 300 a day; our own count keeps us under it, by the India day.
    daily_cap: int = Field(default=300, ge=1)
    # 3.14 job 6: at most this many rows a run, so one run stays inside its 30 s.
    finder_batch_limit: int = Field(default=500, ge=1)
    # Rounds of the send task a row gets (each up to 5 tries). The wait doubles each round from
    # `round_wait_seconds`: 5, 10, 20, 40, 80 min, so a provider down for about 2.5 hours is
    # still repaired by the finder (3.13, D24); then the row stays `failed` and the alert shows it.
    max_rounds: int = Field(default=6, ge=1)
    round_wait_seconds: int = Field(default=300, ge=1)
    # 3.12 job 8: the reminder goes this long before the Show (low-level 6: 24 h, a setting).
    reminder_lead_seconds: int = Field(default=24 * 60 * 60, ge=1)
    # Standard 06: at most this many reminder rows a run; the next run takes the rest.
    reminder_batch_limit: int = Field(default=500, ge=1)

    @field_validator("sender_address")
    @classmethod
    def _is_an_address(cls, value: str) -> str:
        if not _ADDRESS.fullmatch(value):
            raise ValueError("must be an email address, like no-reply@example.com")
        return value


class EmailUnavailable(Exception):
    """The email did not leave, and a later try may work: no connection, a timeout, a broken TLS
    start, or a temporary refusal (an SMTP 4xx reply). The send task retries it (3.14 job 5)."""

    def __init__(self, reason: str, *, code: int | None = None) -> None:
        super().__init__(reason)
        self.code = code


class EmailNotSending(Exception):
    """Job 5 was handed a row it does not hold: only a `sending` row is sent (standard 06). A
    second delivery of a task whose row is already `sent` ends here and sends nothing."""

    def __init__(self, email_id: object, status: str) -> None:
        # Both in `args`: Celery rebuilds a task's exception from them (pickle), and a message
        # alone made it an `UnpickleableExceptionWrapper`.
        super().__init__(str(email_id), status)
        self.status = status

    def __str__(self) -> str:
        return f"email {self.args[0]} is {self.status}, not sending"


class EmailRefused(Exception):
    """The server refused the email for good (an SMTP 5xx reply): sending it again cannot work,
    so it is not retried (3.20)."""

    def __init__(self, reason: str, *, code: int) -> None:
        super().__init__(reason)
        self.code = code
