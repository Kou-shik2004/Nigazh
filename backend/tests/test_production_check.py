"""The production check refuses known bad values in production only (low-level 6)."""

from dataclasses import dataclass

import pytest
from pydantic import SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict

from src import main
from src.core import config
from tests.support import make_settings, running

GOOD_SECRET = "k" * 32
# Production needs Sentry on; these tests turn it on so each checks only its own rule.
PRODUCTION = {
    "environment": "production",
    "use_sentry": True,
    "sentry_dsn": "https://0123456789abcdef0123456789abcdef@o1.ingest.example.invalid/42",
}


class FakeSettings(BaseSettings):
    """A settings class with one secret, made only for these tests."""

    model_config = SettingsConfigDict(env_prefix="CONCERT_FAKE_")

    signing_key: SecretStr


@dataclass(frozen=True)
class WithSecret(config.Settings):
    fake: FakeSettings


def with_secret(secret: str, environment: str = "production") -> WithSecret:
    base = make_settings(**(PRODUCTION | {"environment": environment}))
    return WithSecret(core=base.core, fake=FakeSettings(signing_key=SecretStr(secret)))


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
        assert (await client.get("/api/docs")).status_code == 404
        assert (await client.get("/api/openapi.json")).status_code == 404
        assert (await client.get("/docs")).status_code == 404
        assert (await client.get("/redoc")).status_code == 404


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


def test_production_accepts_a_32_character_secret() -> None:
    main.create_app(with_secret(GOOD_SECRET))


@pytest.mark.parametrize("environment", ["development", "test", "staging"])
def test_other_environments_skip_the_check(environment: str) -> None:
    main.create_app(with_secret("", environment=environment))
    main.create_app(make_settings(environment=environment, docs_enabled=True))


def test_every_failure_is_named_at_once() -> None:
    settings = with_secret("short")
    settings = WithSecret(
        core=make_settings(**PRODUCTION, docs_enabled=True).core, fake=settings.fake
    )

    assert sorted(refusal(settings)) == [
        "CONCERT_CORE_DOCS_ENABLED: the API docs must be off in production",
        "CONCERT_FAKE_SIGNING_KEY: the secret is shorter than 32 characters",
    ]
