"""Sentry is an optional integration: off when unset (with a warning), on in production only."""

import json
import os

import pytest
import sentry_sdk

from src import main
from src.core import config
from src.core import logging as core_logging
from tests.support import PRODUCTION_READY, make_settings, settings_env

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
    for name, value in settings_env().items():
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
        main.create_app(make_settings(environment="production", **PRODUCTION_READY))

    assert caught.value.lines == ["CONCERT_CORE_USE_SENTRY: Sentry must be on in production"]


def test_production_starts_with_sentry_on() -> None:
    main.create_app(
        make_settings(environment="production", use_sentry=True, sentry_dsn=DSN, **PRODUCTION_READY)
    )

    assert sentry_sdk.get_client().options["environment"] == "production"


@pytest.mark.parametrize(
    ("breadcrumb", "kept"),
    [
        # An outgoing HTTP call: its URL holds the Clerk user ID (low-level 7, Personal data).
        (
            {
                "type": "http",
                "category": "httplib",
                "data": {"url": "https://api.clerk.com/v1/users/user_2fake"},
            },
            False,
        ),
        ({"type": "http", "category": "httpx", "data": {"url": "https://x.example/y"}}, False),
        # Everything else stays: a log line, a database or store command, a navigation.
        ({"type": "default", "category": "log", "message": "task_started"}, True),
        ({"type": "query", "category": "redis", "message": "LPUSH celery"}, True),
        ({"category": "no-type-at-all"}, True),
    ],
)
def test_an_outgoing_http_call_leaves_no_breadcrumb(
    breadcrumb: dict[str, object], kept: bool
) -> None:
    # `init_sentry` hands this to the SDK as `before_breadcrumb`; the real worker's event is read
    # in `test_clerk_job_process.py`.
    result = core_logging._drop_http_breadcrumbs(breadcrumb, {})

    assert (result is breadcrumb) is kept
    assert (result is None) is (not kept)
