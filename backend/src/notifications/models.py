"""Notifications: the email settings, the kinds of email and the email client's errors (3.20)."""

import re
from enum import StrEnum

from pydantic import Field, HttpUrl, SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

# An address for the envelope and the From header: one `@`, no space and no line break. The
# provider checks the rest; this only stops a value that cannot be an address at start.
_ADDRESS = re.compile(r"[^@\s]+@[^@\s]+\.[^@\s]+")


class EmailKind(StrEnum):
    """The emails this app sends (3.20). Refund and date change emails come with B12 (jobs 3,
    10)."""

    TICKET = "ticket"
    ORGANIZER_DECISION = "organizer_decision"
    REMINDER = "reminder"


# Who goes first near the daily cap (3.20): 1 ticket, 2 the Organizer's decision, 3 reminder.
PRIORITY: dict[EmailKind, int] = {
    EmailKind.TICKET: 1,
    EmailKind.ORGANIZER_DECISION: 2,
    EmailKind.REMINDER: 3,
}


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


class EmailRefused(Exception):
    """The server refused the email for good (an SMTP 5xx reply): sending it again cannot work,
    so it is not retried (3.20)."""

    def __init__(self, reason: str, *, code: int) -> None:
        super().__init__(reason)
        self.code = code
