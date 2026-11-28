"""Every log line has the shape of low-level 7, Logs, in JSON or console text by setting."""

import json
import logging
import re
from typing import Any

import pytest
import structlog

from src import main
from tests.support import make_settings

ISO_UTC = re.compile(r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d\.\d+Z$")


def json_lines(text: str) -> list[dict[str, Any]]:
    return [json.loads(line) for line in text.splitlines() if line.strip()]


def test_a_json_line_carries_every_field(capsys: pytest.CaptureFixture[str]) -> None:
    main.create_app(make_settings(log_format="json", release="9f2c1ab"))
    capsys.readouterr()

    structlog.get_logger("src.shows.service").info("show_created", show_id="s-1")

    [line] = json_lines(capsys.readouterr().out)
    timestamp = line.pop("timestamp")
    assert isinstance(timestamp, str) and ISO_UTC.match(timestamp)
    assert line == {
        "event": "show_created",
        "show_id": "s-1",
        "level": "info",
        "logger": "src.shows.service",
        "service": "api",
        "environment": "test",
        "release": "9f2c1ab",
    }


def test_a_stdlib_record_gets_the_same_fields(capsys: pytest.CaptureFixture[str]) -> None:
    main.create_app(make_settings(log_format="json", release="9f2c1ab"))
    capsys.readouterr()

    logging.getLogger("uvicorn.error").warning("Invalid HTTP request received.")

    [line] = json_lines(capsys.readouterr().out)
    line.pop("timestamp")
    assert line == {
        "event": "Invalid HTTP request received.",
        "level": "warning",
        "logger": "uvicorn.error",
        "service": "api",
        "environment": "test",
        "release": "9f2c1ab",
    }


@pytest.mark.parametrize("source", ["structlog", "stdlib"])
def test_an_exception_keeps_its_traceback_in_json(
    capsys: pytest.CaptureFixture[str], source: str
) -> None:
    main.create_app(make_settings(log_format="json"))
    capsys.readouterr()

    try:
        raise ValueError("seat 12 vanished")
    except ValueError:
        if source == "structlog":
            structlog.get_logger("src.test").exception("unhandled_error")
        else:
            logging.getLogger("uvicorn.error").exception("Exception in ASGI application")

    [line] = json_lines(capsys.readouterr().out)
    assert line["level"] == "error"
    [frame_info] = line["exception"]
    assert frame_info["exc_type"] == "ValueError"
    assert frame_info["exc_value"] == "seat 12 vanished"


@pytest.mark.parametrize("source", ["structlog", "stdlib"])
def test_a_traceback_holds_no_local_variable(
    capsys: pytest.CaptureFixture[str], source: str
) -> None:
    # Celery's own frame holds a task's arguments (`args=['user_...']`) and a route's frame holds
    # whatever it was given, so a traceback with its locals would write a Clerk user ID, a token
    # or an email into the log (low-level 7, Personal data; structlog's recipes warn of it).
    main.create_app(make_settings(log_format="json"))
    capsys.readouterr()

    def fails(clerk_user_id: str) -> None:
        local_email = "asha.rao@example.org"
        raise ValueError(f"cannot copy {len(clerk_user_id)} {len(local_email)}")

    try:
        fails("user_2fakelocalvariable")
    except ValueError:
        if source == "structlog":
            structlog.get_logger("src.test").exception("unhandled_error")
        else:
            logging.getLogger("uvicorn.error").exception("Exception in ASGI application")

    out = capsys.readouterr().out
    [line] = json_lines(out)
    frames = line["exception"][0]["frames"]
    assert frames[-1]["name"] == "fails"
    assert all("locals" not in frame for frame in frames)
    assert "user_2fakelocalvariable" not in out
    assert "asha.rao@example.org" not in out


def test_uvicorn_access_writes_nothing(capsys: pytest.CaptureFixture[str]) -> None:
    main.create_app(make_settings(log_format="json"))
    capsys.readouterr()

    logging.getLogger("uvicorn.access").info('127.0.0.1 - "GET / HTTP/1.1" 200')

    assert capsys.readouterr().out == ""


def test_httpx_writes_no_request_line(capsys: pytest.CaptureFixture[str]) -> None:
    # Its line holds the URL, and a call to Clerk's API has the user's ID in it (low-level 7,
    # Personal data): `HTTP Request: GET https://api.clerk.com/v1/users/user_...`.
    main.create_app(make_settings(log_format="json"))
    capsys.readouterr()

    logging.getLogger("httpx").info(
        'HTTP Request: GET https://api.clerk.com/v1/users/user_2fake "HTTP/1.1 200 OK"'
    )

    assert capsys.readouterr().out == ""


def test_httpx_still_writes_a_warning(capsys: pytest.CaptureFixture[str]) -> None:
    # Only the request line is silenced: a problem it reports must still show.
    main.create_app(make_settings(log_format="json"))
    capsys.readouterr()

    logging.getLogger("httpx").warning("a real problem")

    [line] = json_lines(capsys.readouterr().out)
    assert (line["event"], line["level"]) == ("a real problem", "warning")


def test_celery_pool_writes_no_task_arguments_even_at_debug(
    capsys: pytest.CaptureFixture[str],
) -> None:
    # Development runs at DEBUG, where the pool writes each task's arguments, and a Clerk job's
    # argument is the user's ID (13-10 app run: 51 lines). Its warnings are kept.
    main.create_app(make_settings(log_format="json", log_level="DEBUG"))
    capsys.readouterr()

    logging.getLogger("celery.pool").debug(
        "TaskPool: Apply (args:('accounts.delete_account', {'argsrepr': \"('user_2fake',)\"}))"
    )
    logging.getLogger("celery.pool").warning("a real problem")

    [line] = json_lines(capsys.readouterr().out)
    assert (line["event"], line["level"]) == ("a real problem", "warning")


def test_uvicorns_own_handlers_are_removed(capsys: pytest.CaptureFixture[str]) -> None:
    # A handler left on uvicorn's logger would write each of its lines twice.
    logging.getLogger("uvicorn.error").addHandler(logging.StreamHandler())
    main.create_app(make_settings(log_format="json"))
    capsys.readouterr()

    logging.getLogger("uvicorn.error").error("boom")

    captured = capsys.readouterr()
    assert len(json_lines(captured.out)) == 1
    assert captured.err == ""


def test_console_format_writes_text(capsys: pytest.CaptureFixture[str]) -> None:
    main.create_app(make_settings(log_format="console"))
    capsys.readouterr()

    structlog.get_logger("src.test").info("show_created", show_id="s-1")

    # The console renderer colours its output; remove the colour codes before reading it.
    out = re.sub(r"\x1b\[[0-9;]*m", "", capsys.readouterr().out)
    assert "show_created" in out
    assert "show_id=s-1" in out
    with pytest.raises(json.JSONDecodeError):
        json.loads(out)


@pytest.mark.parametrize(
    ("level", "kept"),
    [
        ("DEBUG", ["debug_line", "info_line", "warning_line"]),
        ("INFO", ["info_line", "warning_line"]),
        ("WARNING", ["warning_line"]),
        ("ERROR", []),
    ],
)
def test_the_level_setting_drops_lower_lines(
    capsys: pytest.CaptureFixture[str], level: str, kept: list[str]
) -> None:
    main.create_app(make_settings(log_format="json", log_level=level))
    capsys.readouterr()

    log = structlog.get_logger("src.test")
    log.debug("debug_line")
    log.info("info_line")
    log.warning("warning_line")

    assert [line["event"] for line in json_lines(capsys.readouterr().out)] == kept


def test_defaults_are_json_at_info() -> None:
    core = make_settings().core

    assert core.log_format == "json"
    assert core.log_level == "INFO"
