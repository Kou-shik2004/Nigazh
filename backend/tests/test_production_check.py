"""The production check refuses known bad values in production only (low-level 6)."""

import dataclasses
from dataclasses import dataclass

import pytest
from pydantic import SecretStr, ValidationError
from pydantic_settings import BaseSettings, SettingsConfigDict

from src import main
from src.core import config
from tests.assertions import assert_error
from tests.support import (
    PRODUCTION_READY,
    accounts_settings,
    make_settings,
    queue_settings,
    running,
)

GOOD_SECRET = "k" * 32
# Every value production requires, so each test below checks only its own rule.
PRODUCTION = {
    "environment": "production",
    "use_sentry": True,
    "sentry_dsn": "https://0123456789abcdef0123456789abcdef@o1.ingest.example.invalid/42",
} | PRODUCTION_READY


class FakeSettings(BaseSettings):
    """A settings class with one secret, made only for these tests."""

    model_config = SettingsConfigDict(env_prefix="CONCERT_FAKE_")

    signing_key: SecretStr


@dataclass(frozen=True)
class WithSecret(config.Settings):
    fake: FakeSettings


def with_secret(secret: str, environment: str = "production") -> WithSecret:
    base = make_settings(**(PRODUCTION | {"environment": environment}))
    return WithSecret(
        core=base.core,
        accounts=base.accounts,
        reservations=base.reservations,
        payments=base.payments,
        bookings=base.bookings,
        notifications=base.notifications,
        shows=base.shows,
        queue=base.queue,
        fake=FakeSettings(signing_key=SecretStr(secret)),
    )


def refusal(settings: config.Settings) -> list[str]:
    with pytest.raises(config.ProductionCheckError) as caught:
        main.create_app(settings)
    return caught.value.lines


async def test_docs_answer_when_on() -> None:
    async with running(make_settings(docs_enabled=True)) as (_, client):
        assert (await client.get("/api/docs")).status_code == 200
        assert (await client.get("/api/openapi.json")).status_code == 200


async def test_docs_are_hidden_by_default() -> None:
    async with running(make_settings()) as (_, client):
        # The JSON 404 every unknown path gets, so nothing tells that docs exist elsewhere.
        for path in ["/api/docs", "/api/openapi.json", "/docs", "/redoc"]:
            assert_error(await client.get(path), 404, "NOT_FOUND")


def test_production_refuses_docs_on() -> None:
    lines = refusal(make_settings(**PRODUCTION, docs_enabled=True))

    assert lines == ["CONCERT_CORE_DOCS_ENABLED: the API docs must be off in production"]


@pytest.mark.parametrize(
    ("secret", "reason"),
    [
        ("", "is empty"),
        ("k" * 31, "is shorter than 32 characters"),
        ("changethis-" + "k" * 30, "is a placeholder"),
        ("CHANGEME" + "k" * 30, "is a placeholder"),
        ("a-ChangeThis-b" + "k" * 30, "is a placeholder"),
    ],
)
def test_production_refuses_a_weak_secret(secret: str, reason: str) -> None:
    lines = refusal(with_secret(secret))

    assert lines == [f"CONCERT_FAKE_SIGNING_KEY: the secret {reason}"]


def test_production_names_a_weak_clerk_secret_key() -> None:
    # The accounts area's secret is covered by the same rule, with no code of its own.
    weak = accounts_settings(clerk_secret_key="sk_test_short")  # noqa: S106
    lines = refusal(dataclasses.replace(make_settings(**PRODUCTION), accounts=weak))

    assert lines == ["CONCERT_ACCOUNTS_CLERK_SECRET_KEY: the secret is shorter than 32 characters"]


def test_production_names_a_weak_device_cookie_key_by_its_id() -> None:
    # The keys are a map of secrets: the rule looks inside it, and a rotation's old key counts too.
    weak = accounts_settings(
        device_cookie_keys={"1": "d" * 40, "2": "short", "3": "changethis-" + "x" * 30},
        device_cookie_signing_key_id="1",
    )
    lines = refusal(dataclasses.replace(make_settings(**PRODUCTION), accounts=weak))

    assert lines == [
        "CONCERT_ACCOUNTS_DEVICE_COOKIE_KEYS (key id 2): the secret is shorter than 32 characters",
        "CONCERT_ACCOUNTS_DEVICE_COOKIE_KEYS (key id 3): the secret is a placeholder",
    ]


@pytest.mark.parametrize(
    ("setting", "line"),
    [
        (
            {"turnstile_hostname": "example.com"},
            "CONCERT_QUEUE_TURNSTILE_HOSTNAME: example.com is the test keys' answer; name the "
            "site's own host",
        ),
        (
            {"turnstile_url": "http://challenges.cloudflare.com/turnstile/v0/siteverify"},
            "CONCERT_QUEUE_TURNSTILE_URL: must be https in production",
        ),
    ],
)
def test_production_refuses_the_development_turnstile_values(
    setting: dict[str, str], line: str
) -> None:
    queue = queue_settings(**setting)

    assert refusal(dataclasses.replace(make_settings(**PRODUCTION), queue=queue)) == [line]


def test_production_names_a_weak_pass_key_by_its_id() -> None:
    queue = queue_settings(pass_keys={"1": "p" * 40, "2": "short"})

    assert refusal(dataclasses.replace(make_settings(**PRODUCTION), queue=queue)) == [
        "CONCERT_QUEUE_PASS_KEYS (key id 2): the secret is shorter than 32 characters"
    ]


@pytest.mark.parametrize(
    ("secret", "lines"),
    [
        (
            "short",
            ["CONCERT_QUEUE_TURNSTILE_SECRET_KEY: the secret is shorter than 32 characters"],
        ),
        # Cloudflare's published test secrets are 35 characters, so the length rule passes them.
        *[
            (
                f"{digit}x0000000000000000000000000000000AA",
                [
                    "CONCERT_QUEUE_TURNSTILE_SECRET_KEY: Cloudflare's test secrets are refused "
                    "in production"
                ],
            )
            for digit in "123"
        ],
    ],
)
def test_production_refuses_a_weak_or_a_test_turnstile_secret(
    secret: str, lines: list[str]
) -> None:
    queue = queue_settings(turnstile_secret_key=secret)

    assert refusal(dataclasses.replace(make_settings(**PRODUCTION), queue=queue)) == lines


def test_production_accepts_a_32_character_secret() -> None:
    main.create_app(with_secret(GOOD_SECRET))


@pytest.mark.parametrize("environment", ["development", "test", "staging"])
def test_other_environments_skip_the_check(environment: str) -> None:
    main.create_app(with_secret("", environment=environment))
    main.create_app(make_settings(environment=environment, docs_enabled=True))


def test_every_failure_is_named_at_once() -> None:
    settings = with_secret("short")
    settings = WithSecret(
        core=make_settings(**PRODUCTION, docs_enabled=True).core,
        accounts=settings.accounts,
        reservations=settings.reservations,
        payments=settings.payments,
        bookings=settings.bookings,
        notifications=settings.notifications,
        shows=settings.shows,
        queue=settings.queue,
        fake=settings.fake,
    )

    assert sorted(refusal(settings)) == [
        "CONCERT_CORE_DOCS_ENABLED: the API docs must be off in production",
        "CONCERT_FAKE_SIGNING_KEY: the secret is shorter than 32 characters",
    ]


def test_production_refuses_the_default_database_user() -> None:
    lines = refusal(make_settings(**PRODUCTION, database_user="postgres"))

    assert lines == [
        "CONCERT_CORE_DATABASE_USER: the default user postgres is refused; use the app's own user"
    ]


def test_production_refuses_a_database_without_tls() -> None:
    lines = refusal(make_settings(**PRODUCTION | {"database_ssl_mode": "disable"}))

    assert lines == ["CONCERT_CORE_DATABASE_SSL_MODE: must be verify-full in production"]


@pytest.mark.parametrize("environment", ["development", "production"])
def test_verify_full_needs_the_certificate_bundle(environment: str) -> None:
    with pytest.raises(ValidationError) as caught:
        make_settings(environment=environment, database_ssl_mode="verify-full")

    assert "CONCERT_CORE_DATABASE_SSL_ROOT_CERT: required when" in str(caught.value)


def test_verify_full_refuses_a_missing_file() -> None:
    with pytest.raises(ValidationError):
        make_settings(database_ssl_mode="verify-full", database_ssl_root_cert="/no/such/bundle.pem")


@pytest.mark.parametrize(
    ("password", "reason"),
    [("short", "is shorter than 32 characters"), ("changethis-" + "k" * 30, "is a placeholder")],
)
def test_production_refuses_a_weak_migration_password(password: str, reason: str) -> None:
    migration = config.MigrationSettings(
        database_user="concert_migrator", database_password=SecretStr(password)
    )

    with pytest.raises(config.ProductionCheckError) as caught:
        config.check_production(make_settings(**PRODUCTION), migration)

    assert caught.value.lines == [f"CONCERT_MIGRATION_DATABASE_PASSWORD: the secret {reason}"]


def test_production_accepts_a_strong_migration_password() -> None:
    migration = config.MigrationSettings(
        database_user="concert_migrator", database_password=SecretStr(GOOD_SECRET)
    )

    config.check_production(make_settings(**PRODUCTION), migration)


def test_production_refuses_telemetry_without_an_endpoint() -> None:
    lines = refusal(make_settings(**(PRODUCTION | {"otlp_endpoint": None})))

    assert lines == [
        "CONCERT_CORE_OTLP_ENDPOINT: telemetry must be on in production (the collector's address)"
    ]


def test_production_refuses_the_load_tests_signing_key() -> None:
    settings = make_settings(**PRODUCTION)
    settings = dataclasses.replace(
        settings, accounts=accounts_settings(load_test_key="a-load-test-key-of-32-characters")
    )

    assert refusal(settings) == [
        "CONCERT_ACCOUNTS_LOAD_TEST_KEY: the load test's signing key is refused in production"
    ]
