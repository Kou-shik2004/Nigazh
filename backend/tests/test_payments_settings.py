"""The payments settings reach their client, and the app refuses to start without the keys (09-01).

D20 (the keys are required at start), low-level 6 ("Every setting reaches its client").
"""

import dataclasses
import json
from datetime import UTC, datetime

import pytest
from asgi_lifespan import LifespanManager
from pydantic import ValidationError
from structlog.testing import capture_logs

from src import main
from src.core import config
from tests.support import (
    PRODUCTION_READY,
    make_settings,
    payments_settings,
    settings_env,
)
from tests.test_production_check import refusal


def test_the_app_refuses_to_start_without_the_razorpay_keys(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    for name, value in settings_env().items():
        monkeypatch.setenv(name, value)
    monkeypatch.delenv("CONCERT_PAYMENTS_RAZORPAY_KEY_ID")
    monkeypatch.delenv("CONCERT_PAYMENTS_RAZORPAY_KEY_SECRET")

    with pytest.raises(config.SettingsError) as caught:
        config.load_settings()

    assert [line.split(":")[0] for line in caught.value.lines] == [
        "CONCERT_PAYMENTS_RAZORPAY_KEY_ID",
        "CONCERT_PAYMENTS_RAZORPAY_KEY_SECRET",
    ]


def test_every_payments_setting_is_read_from_its_variable(monkeypatch: pytest.MonkeyPatch) -> None:
    for name, value in settings_env().items():
        monkeypatch.setenv(name, value)
    monkeypatch.setenv("CONCERT_PAYMENTS_RAZORPAY_API_URL", "https://razorpay.example.test")
    monkeypatch.setenv("CONCERT_PAYMENTS_RAZORPAY_CONNECT_TIMEOUT_SECONDS", "1.5")
    monkeypatch.setenv("CONCERT_PAYMENTS_RAZORPAY_READ_TIMEOUT_SECONDS", "3.5")
    monkeypatch.setenv("CONCERT_PAYMENTS_BREAKER_FAIL_MAX", "7")
    monkeypatch.setenv("CONCERT_PAYMENTS_BREAKER_RESET_SECONDS", "12.5")

    payments = config.load_settings().payments

    assert (
        payments.razorpay_api_url,
        payments.razorpay_connect_timeout_seconds,
        payments.razorpay_read_timeout_seconds,
        payments.breaker_fail_max,
        payments.breaker_reset_seconds,
    ) == ("https://razorpay.example.test", 1.5, 3.5, 7, 12.5)


def test_the_reconciliation_settings_are_read_from_their_variables(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # 3.7 step 5 and 3.14 job 2: 2 minutes, Razorpay's 3 days, 500 rows; here other values.
    for name, value in settings_env().items():
        monkeypatch.setenv(name, value)
    monkeypatch.setenv("CONCERT_PAYMENTS_RECONCILE_AFTER_SECONDS", "45")
    monkeypatch.setenv("CONCERT_PAYMENTS_RECONCILE_GIVE_UP_HOURS", "30")
    monkeypatch.setenv("CONCERT_PAYMENTS_RECONCILE_BATCH_LIMIT", "40")

    payments = config.load_settings().payments

    assert (
        payments.reconcile_after_seconds,
        payments.reconcile_give_up_hours,
        payments.reconcile_batch_limit,
    ) == (45, 30, 40)


def test_the_reconciliation_settings_default_to_the_designs_numbers() -> None:
    payments = payments_settings()
    assert (
        payments.reconcile_after_seconds,
        payments.reconcile_give_up_hours,
        payments.reconcile_batch_limit,
    ) == (120, 72, 500)


@pytest.mark.parametrize(
    "field",
    ["reconcile_after_seconds", "reconcile_give_up_hours", "reconcile_batch_limit"],
)
def test_a_reconciliation_setting_of_zero_is_refused(field: str) -> None:
    # 0 would mean "every row at once" or "a row with no age": never what is meant.
    with pytest.raises(ValidationError):
        payments_settings(**{field: 0})


async def test_the_lifespan_builds_the_client_from_the_settings_and_closes_it() -> None:
    payments = payments_settings(
        razorpay_api_url="https://razorpay.example.test",
        razorpay_connect_timeout_seconds=1.5,
        razorpay_read_timeout_seconds=3.5,
        breaker_fail_max=7,
        breaker_reset_seconds=12.5,
    )
    app = main.create_app(dataclasses.replace(make_settings(), payments=payments))
    with capture_logs() as logs:
        async with LifespanManager(app):
            client = app.state.razorpay
            assert client.timeout == (1.5, 3.5)
            assert client.api_url == "https://razorpay.example.test"
            assert (client.breaker.fail_max, client.breaker.reset_timeout) == (7, 12.5)

    [ready] = [line for line in logs if line["event"] == "razorpay_ready"]
    # Read back from the built objects; the thread pool's size is the number of connections.
    assert ready == {
        "event": "razorpay_ready",
        "log_level": "info",
        "api_url": "https://razorpay.example.test",
        "connect_timeout_seconds": 1.5,
        "read_timeout_seconds": 3.5,
        "connections": 40,
        "fail_max": 7,
        "reset_seconds": 12.5,
        "mode": "test",
    }
    assert "example-not-a-real-secret" not in json.dumps(logs)


def test_production_takes_the_razorpay_secret_at_the_length_razorpay_issues_it() -> None:
    # 24 characters, as Razorpay issues it; the 32 of the other secrets would refuse every key.
    issued = payments_settings(razorpay_key_secret="r" * 24)
    settings = dataclasses.replace(
        make_settings(environment="production", **_ready()), payments=issued
    )

    main.create_app(settings)


@pytest.mark.parametrize("secret", ["changethis-dev-razorpay-key-secret-placeholder", "CHANGEME24"])
def test_production_refuses_a_placeholder_razorpay_secret(secret: str) -> None:
    weak = payments_settings(razorpay_key_secret=secret)
    settings = dataclasses.replace(
        make_settings(environment="production", **_ready()), payments=weak
    )

    assert refusal(settings) == [
        "CONCERT_PAYMENTS_RAZORPAY_KEY_SECRET: the secret is a placeholder"
    ]


def _ready() -> dict[str, object]:
    return PRODUCTION_READY | {
        "use_sentry": True,
        "sentry_dsn": "https://0123456789abcdef0123456789abcdef@o1.ingest.example.invalid/42",
    }


# The webhook's secret (09-05; 3.7, 3.24 D20 and rotation)

OLD_SECRET = "the-old-one"  # noqa: S105
UNTIL_TEXT = "2026-11-28T04:00:00Z"
NO_OFFSET = "2026-11-28T04:00:00"


def test_the_app_refuses_to_start_without_the_webhook_secret(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    for name, value in settings_env().items():
        monkeypatch.setenv(name, value)
    monkeypatch.delenv("CONCERT_PAYMENTS_RAZORPAY_WEBHOOK_SECRET")

    with pytest.raises(config.SettingsError) as caught:
        config.load_settings()

    assert [line.split(":")[0] for line in caught.value.lines] == [
        "CONCERT_PAYMENTS_RAZORPAY_WEBHOOK_SECRET"
    ]


def test_the_webhook_secrets_are_read_from_their_variables(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    for name, value in settings_env().items():
        monkeypatch.setenv(name, value)
    monkeypatch.setenv("CONCERT_PAYMENTS_RAZORPAY_WEBHOOK_SECRET", "the-new-webhook-secret")
    monkeypatch.setenv("CONCERT_PAYMENTS_RAZORPAY_WEBHOOK_PREVIOUS_SECRET", "the-old-one")
    monkeypatch.setenv(
        "CONCERT_PAYMENTS_RAZORPAY_WEBHOOK_PREVIOUS_SECRET_UNTIL", "2026-11-28T09:30:00+05:30"
    )

    payments = config.load_settings().payments

    assert payments.razorpay_webhook_secret.get_secret_value() == "the-new-webhook-secret"
    assert payments.razorpay_webhook_previous_secret is not None
    assert payments.razorpay_webhook_previous_secret.get_secret_value() == "the-old-one"
    assert payments.razorpay_webhook_previous_secret_until == datetime(
        2026, 11, 28, 4, 0, tzinfo=UTC
    )


def test_with_no_rotation_both_previous_values_are_empty(monkeypatch: pytest.MonkeyPatch) -> None:
    # `.env.example` leaves both empty: no rotation in progress.
    for name, value in settings_env().items():
        monkeypatch.setenv(name, value)
    monkeypatch.setenv("CONCERT_PAYMENTS_RAZORPAY_WEBHOOK_PREVIOUS_SECRET", "")
    monkeypatch.setenv("CONCERT_PAYMENTS_RAZORPAY_WEBHOOK_PREVIOUS_SECRET_UNTIL", "")

    payments = config.load_settings().payments

    assert payments.razorpay_webhook_previous_secret is None
    assert payments.razorpay_webhook_previous_secret_until is None


@pytest.mark.parametrize(
    "values",
    [
        {"razorpay_webhook_previous_secret": "the-old-one"},
        {"razorpay_webhook_previous_secret_until": "2026-11-28T04:00:00Z"},
    ],
    ids=["secret-without-time", "time-without-secret"],
)
def test_the_previous_secret_and_its_end_come_together(values: dict[str, str]) -> None:
    with pytest.raises(ValidationError, match="come together"):
        payments_settings(**values)


def test_the_end_of_the_previous_secret_needs_its_offset() -> None:
    # A time with no offset is read in nobody knows which zone: hours of overlap gained or lost.
    with pytest.raises(ValidationError):
        payments_settings(
            razorpay_webhook_previous_secret=OLD_SECRET,
            razorpay_webhook_previous_secret_until=NO_OFFSET,
        )


@pytest.mark.parametrize(
    ("secret", "problem"),
    [
        ("changethis-dev-razorpay-webhook-secret-placeholder", "is a placeholder"),
        # We choose this secret (unlike the key secret Razorpay issues), so the 32 apply.
        ("w" * 31, "is shorter than 32 characters"),
    ],
)
def test_production_refuses_a_weak_webhook_secret(secret: str, problem: str) -> None:
    weak = payments_settings(razorpay_key_secret="r" * 24, razorpay_webhook_secret=secret)
    settings = dataclasses.replace(
        make_settings(environment="production", **_ready()), payments=weak
    )

    assert refusal(settings) == [f"CONCERT_PAYMENTS_RAZORPAY_WEBHOOK_SECRET: the secret {problem}"]


def test_production_refuses_a_weak_previous_webhook_secret() -> None:
    weak = payments_settings(
        razorpay_key_secret="r" * 24,
        razorpay_webhook_secret="w" * 32,
        razorpay_webhook_previous_secret="w" * 31,
        razorpay_webhook_previous_secret_until=UNTIL_TEXT,
    )
    settings = dataclasses.replace(
        make_settings(environment="production", **_ready()), payments=weak
    )

    assert refusal(settings) == [
        "CONCERT_PAYMENTS_RAZORPAY_WEBHOOK_PREVIOUS_SECRET: "
        "the secret is shorter than 32 characters"
    ]
