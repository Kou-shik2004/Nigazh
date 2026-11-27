"""The email settings: required at start, read from their variables, checked in production, and
read back from the built client (10-01; D20, low-level 6, H1)."""

import dataclasses
import json

import pytest
from pydantic import ValidationError
from structlog.testing import capture_logs

from src.core import config
from src.notifications import client as email_client
from src.notifications import models as notifications_models
from tests.support import (
    PRODUCTION_READY,
    make_settings,
    notifications_settings,
    settings_env,
)
from tests.test_production_check import refusal

PRODUCTION = PRODUCTION_READY | {
    "environment": "production",
    "use_sentry": True,
    "sentry_dsn": "https://0123456789abcdef0123456789abcdef@o1.ingest.example.invalid/42",
}
# Everything production asks of the email settings, so each test changes one thing.
GOOD = {
    "smtp_host": "smtp-relay.brevo.com",
    "smtp_port": 587,
    "smtp_plain": False,
    "smtp_password": "b" * 40,
    "public_base_url": "https://tickets.example.in",
}


def production_with(**email: object) -> config.Settings:
    settings = make_settings(**PRODUCTION)
    return dataclasses.replace(settings, notifications=notifications_settings(**(GOOD | email)))


def test_the_app_refuses_to_start_without_the_email_settings(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    for name, value in settings_env().items():
        monkeypatch.setenv(name, value)
    for name in [
        "HOST",
        "USER",
        "PASSWORD",
    ]:
        monkeypatch.delenv(f"CONCERT_NOTIFICATIONS_SMTP_{name}")
    monkeypatch.delenv("CONCERT_NOTIFICATIONS_SENDER_NAME")
    monkeypatch.delenv("CONCERT_NOTIFICATIONS_SENDER_ADDRESS")
    monkeypatch.delenv("CONCERT_NOTIFICATIONS_PUBLIC_BASE_URL")

    with pytest.raises(config.SettingsError) as caught:
        config.load_settings()

    assert [line.split(":")[0] for line in caught.value.lines] == [
        "CONCERT_NOTIFICATIONS_SMTP_HOST",
        "CONCERT_NOTIFICATIONS_SMTP_USER",
        "CONCERT_NOTIFICATIONS_SMTP_PASSWORD",
        "CONCERT_NOTIFICATIONS_SENDER_NAME",
        "CONCERT_NOTIFICATIONS_SENDER_ADDRESS",
        "CONCERT_NOTIFICATIONS_PUBLIC_BASE_URL",
    ]


def test_every_email_setting_is_read_from_its_variable(monkeypatch: pytest.MonkeyPatch) -> None:
    for name, value in settings_env().items():
        monkeypatch.setenv(name, value)
    values = {
        "SMTP_HOST": "smtp.example.net",
        "SMTP_PORT": "2525",
        "SMTP_USER": "relay-user",
        "SMTP_PASSWORD": "relay-password-example",
        "SMTP_PLAIN": "false",
        "SMTP_TIMEOUT_SECONDS": "7.5",
        "SENDER_NAME": "Staging Tickets",
        "SENDER_ADDRESS": "staging@tickets.example.in",
        "PUBLIC_BASE_URL": "https://staging.tickets.example.in",
    }
    for name, value in values.items():
        monkeypatch.setenv(f"CONCERT_NOTIFICATIONS_{name}", value)

    email = config.load_settings().notifications

    assert (
        email.smtp_host,
        email.smtp_port,
        email.smtp_user,
        email.smtp_password.get_secret_value(),
        email.smtp_plain,
        email.smtp_timeout_seconds,
        email.sender_name,
        email.sender_address,
        str(email.public_base_url),
    ) == (
        "smtp.example.net",
        2525,
        "relay-user",
        "relay-password-example",
        False,
        7.5,
        "Staging Tickets",
        "staging@tickets.example.in",
        "https://staging.tickets.example.in/",
    )


def test_the_defaults_are_brevos_port_starttls_and_10_seconds() -> None:
    values = {
        "smtp_host": "smtp-relay.brevo.com",
        "smtp_user": "u",
        "smtp_password": "p",
        "sender_name": "n",
        "sender_address": "a@b.example",
        "public_base_url": "https://tickets.example.in",
    }
    email = notifications_models.NotificationsSettings.model_validate(values)

    assert (email.smtp_port, email.smtp_plain, email.smtp_timeout_seconds) == (587, False, 10.0)
    # Job 8 (10-04): a day before the Show (3.12, low-level 6), 500 rows a run (standard 06).
    assert (email.reminder_lead_seconds, email.reminder_batch_limit) == (86400, 500)


def test_the_reminder_settings_are_read_from_their_variables(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    for name, value in settings_env().items():
        monkeypatch.setenv(name, value)
    monkeypatch.setenv("CONCERT_NOTIFICATIONS_REMINDER_LEAD_SECONDS", "3600")
    monkeypatch.setenv("CONCERT_NOTIFICATIONS_REMINDER_BATCH_LIMIT", "25")

    email = config.load_settings().notifications

    assert (email.reminder_lead_seconds, email.reminder_batch_limit) == (3600, 25)


@pytest.mark.parametrize("name", ["reminder_lead_seconds", "reminder_batch_limit"])
def test_the_reminder_settings_are_at_least_1(name: str) -> None:
    assert getattr(notifications_settings(**{name: 1}), name) == 1
    with pytest.raises(ValidationError):
        notifications_settings(**{name: 0})


@pytest.mark.parametrize(
    ("address", "accepted"),
    [
        ("tickets@concert.example", True),
        ("no-reply@mail.tickets.example.in", True),
        ("tickets", False),
        ("tickets@concert", False),
        ("two@at@concert.example", False),
        ("with space@concert.example", False),
        ("tickets@concert.example\r\nBcc: x@y.example", False),
        ("", False),
    ],
)
def test_the_sender_address_must_be_an_address(address: str, accepted: bool) -> None:
    if accepted:
        assert notifications_settings(sender_address=address).sender_address == address
    else:
        with pytest.raises(ValidationError, match="must be an email address"):
            notifications_settings(sender_address=address)


@pytest.mark.parametrize(
    ("seconds", "accepted"), [(0, False), (0.5, True), (29.9, True), (30, False)]
)
def test_the_timeout_is_above_0_and_under_the_tasks_30_seconds(
    seconds: float, accepted: bool
) -> None:
    if accepted:
        assert notifications_settings(smtp_timeout_seconds=seconds).smtp_timeout_seconds == seconds
    else:
        with pytest.raises(ValidationError):
            notifications_settings(smtp_timeout_seconds=seconds)


def test_production_takes_good_email_settings() -> None:
    config.check_production(production_with())


@pytest.mark.parametrize(
    ("email", "line"),
    [
        (
            {"smtp_plain": True},
            "CONCERT_NOTIFICATIONS_SMTP_PLAIN: plain SMTP is for Mailpit only; "
            "production uses STARTTLS",
        ),
        (
            {"smtp_host": "mailpit"},
            "CONCERT_NOTIFICATIONS_SMTP_HOST: points at Mailpit, the local email catcher",
        ),
        (
            {"smtp_host": "MailPit.internal"},
            "CONCERT_NOTIFICATIONS_SMTP_HOST: points at Mailpit, the local email catcher",
        ),
        (
            {"public_base_url": "http://tickets.example.in"},
            "CONCERT_NOTIFICATIONS_PUBLIC_BASE_URL: must be https in production",
        ),
        (
            {"smtp_password": "changethis-dev-smtp-password-placeholder"},
            "CONCERT_NOTIFICATIONS_SMTP_PASSWORD: the secret is a placeholder",
        ),
        (
            {"smtp_password": "b" * 31},
            "CONCERT_NOTIFICATIONS_SMTP_PASSWORD: the secret is shorter than 32 characters",
        ),
    ],
)
def test_production_refuses_an_unsafe_email_setting(email: dict[str, object], line: str) -> None:
    assert refusal(production_with(**email)) == [line]


def test_development_takes_mailpit_plain_and_http() -> None:
    # The same values production refuses, in the environment they are for.
    settings = dataclasses.replace(
        make_settings(),
        notifications=notifications_settings(
            smtp_host="mailpit", smtp_plain=True, public_base_url="http://localhost:5173"
        ),
    )

    config.check_production(settings)


def test_the_client_is_built_from_the_settings_and_says_so() -> None:
    settings = notifications_settings(
        smtp_host="smtp.example.net",
        smtp_port=2525,
        smtp_plain=False,
        smtp_timeout_seconds=7.5,
        sender_name="Staging Tickets",
        sender_address="staging@tickets.example.in",
        public_base_url="https://staging.tickets.example.in",
    )

    with capture_logs() as logs:
        email_client.log_ready(email_client.build_client(settings))

    [ready] = [line for line in logs if line["event"] == "email_client_ready"]
    assert ready == {
        "event": "email_client_ready",
        "log_level": "info",
        "smtp_host": "smtp.example.net",
        "smtp_port": 2525,
        "tls": "starttls",
        "timeout_seconds": 7.5,
        "sender": "staging@tickets.example.in",
        "public_base_url": "https://staging.tickets.example.in",
    }
    assert "example-not-a-real-smtp-password" not in json.dumps(logs)
