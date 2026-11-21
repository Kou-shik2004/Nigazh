"""Sentry is an optional integration: off when unset (with a warning), on in production only."""

import json
import os

import pytest
import sentry_sdk

from src import main
from src.core import config
from tests.support import PRODUCTION_DATABASE, make_settings

# The database settings every start needs, as environment variables (their values are not checked
# here).
REQUIRED_DATABASE = {
    "CONCERT_CORE_DATABASE_HOST": "localhost",
    "CONCERT_CORE_DATABASE_NAME": "concert",
    "CONCERT_CORE_DATABASE_USER": "concert_app",
    "CONCERT_CORE_DATABASE_PASSWORD": "p",
    "CONCERT_CORE_DATABASE_SSL_MODE": "disable",
}

DSN = "https://0123456789abcdef0123456789abcdef@o1.ingest.example.invalid/42"


def events(out: str) -> list[dict[str, object]]:
    return [json.loads(line) for line in out.splitlines() if line.strip()]


def test_off_when_unset_with_one_warning(capsys: pytest.CaptureFixture[str]) -> None:
    main.create_app(make_settings(log_format="json"))

    assert sentry_sdk.get_client().is_active() is False
    warnings = [e for e in events(capsys.readouterr().out) if e["event"] == "sentry_disabled"]
    assert len(warnings) == 1
    assert warnings[0]["level"] == "warning"


def test_on_when_set_and_every_setting_reaches_the_client(
    capsys: pytest.CaptureFixture[str],
) -> None:
    main.create_app(
        make_settings(log_format="json", use_sentry=True, sentry_dsn=DSN, release="9f2c1ab")
    )

    client = sentry_sdk.get_client()
    assert client.is_active() is True
    assert client.options["dsn"] == DSN
    assert client.options["environment"] == "test"
    assert client.options["release"] == "9f2c1ab"
    collection = client.options["data_collection"]
    assert collection["user_info"] is False
    assert collection["cookies"] == {"mode": "off"}
    assert collection["http_bodies"] == []
    out = capsys.readouterr().out
    [ready] = [e for e in events(out) if e["event"] == "sentry_ready"]
    assert ready["sentry_environment"] == "test"
    assert ready["sentry_release"] == "9f2c1ab"
    # The DSN holds the project key: never in a log line (low-level 10, C6).
    assert "0123456789abcdef" not in out


@pytest.mark.parametrize(
    "dsn",
    [
        None,
        # `.env.example` leaves the DSN empty: an empty variable counts as unset.
        "",
    ],
)
def test_on_without_a_dsn_is_refused(monkeypatch: pytest.MonkeyPatch, dsn: str | None) -> None:
    for name in [n for n in os.environ if n.startswith("CONCERT_")]:
        monkeypatch.delenv(name)
    monkeypatch.setenv("CONCERT_CORE_ENVIRONMENT", "test")
    monkeypatch.setenv("CONCERT_CORE_RELEASE", "r")
    for name, value in REQUIRED_DATABASE.items():
        monkeypatch.setenv(name, value)
    monkeypatch.setenv("CONCERT_CORE_USE_SENTRY", "true")
    if dsn is not None:
        monkeypatch.setenv("CONCERT_CORE_SENTRY_DSN", dsn)

    with pytest.raises(config.SettingsError) as caught:
        config.load_settings()

    assert caught.value.lines == [
        "CONCERT_CORE_SENTRY_DSN: required when CONCERT_CORE_USE_SENTRY is true"
    ]


def test_production_refuses_sentry_off() -> None:
    with pytest.raises(config.ProductionCheckError) as caught:
        main.create_app(make_settings(environment="production", **PRODUCTION_DATABASE))

    assert caught.value.lines == ["CONCERT_CORE_USE_SENTRY: Sentry must be on in production"]


def test_production_starts_with_sentry_on() -> None:
    main.create_app(
        make_settings(
            environment="production", use_sentry=True, sentry_dsn=DSN, **PRODUCTION_DATABASE
        )
    )

    assert sentry_sdk.get_client().options["environment"] == "production"
