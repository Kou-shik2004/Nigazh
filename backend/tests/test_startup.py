"""The process started as `python -m src` refuses to run on a missing or malformed setting."""

import os
import signal
import socket
import subprocess
import sys
import time
from pathlib import Path

import httpx
import pytest

from tests.support import DATABASE, SERVICES

BACKEND = Path(__file__).resolve().parent.parent

VALID = {
    "CONCERT_CORE_ENVIRONMENT": "test",
    "CONCERT_CORE_RELEASE": "abc123",
    "CONCERT_CORE_DATABASE_HOST": SERVICES.postgres_host,
    "CONCERT_CORE_DATABASE_PORT": str(SERVICES.postgres_port),
    "CONCERT_CORE_DATABASE_NAME": DATABASE,
    "CONCERT_CORE_DATABASE_USER": "concert_app",
    "CONCERT_CORE_DATABASE_PASSWORD": SERVICES.app_password.get_secret_value(),
    "CONCERT_CORE_DATABASE_SSL_MODE": "disable",
}


def start(env: dict[str, str]) -> subprocess.CompletedProcess[str]:
    """Start the server process with only the given settings, and stop it if it keeps running."""
    base = {k: v for k, v in os.environ.items() if not k.startswith("CONCERT_")}
    return subprocess.run(
        [sys.executable, "-m", "src"],
        cwd=BACKEND,
        env=base | env,
        capture_output=True,
        text=True,
        timeout=20,
        check=False,
    )


def free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port: int = sock.getsockname()[1]
        return port


@pytest.mark.parametrize(
    ("environment", "exit_code"),
    [
        # Uvicorn shuts down gracefully, then raises the captured signal again (uvicorn/server.py,
        # capture_signals), so the process ends by SIGTERM. As a container's PID 1 the kernel
        # ignores that second signal, so `docker stop` shows exit code 0.
        ("test", -signal.SIGTERM),
        # The reloader's supervisor stops its child, then exits by itself.
        ("development", 0),
    ],
)
def test_valid_settings_serve_and_sigterm_stops_cleanly(environment: str, exit_code: int) -> None:
    # Development runs through Uvicorn's reloader and `build_app`; the others serve the app.
    port = free_port()
    process = subprocess.Popen(
        [sys.executable, "-m", "src"],
        cwd=BACKEND,
        env={k: v for k, v in os.environ.items() if not k.startswith("CONCERT_")}
        | VALID
        | {"CONCERT_CORE_PORT": str(port), "CONCERT_CORE_ENVIRONMENT": environment},
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
    )
    try:
        response = None
        deadline = time.monotonic() + 15
        while response is None and time.monotonic() < deadline:
            try:
                response = httpx.get(f"http://127.0.0.1:{port}/no-such-path")
            except httpx.TransportError:
                time.sleep(0.1)
        assert response is not None, "the server never answered"
        assert response.status_code == 404
        # D11: --no-server-header.
        assert "server" not in response.headers
    finally:
        process.send_signal(signal.SIGTERM)
        process.wait(timeout=15)

    assert process.returncode == exit_code
    # The lifespan's shutdown ran to its end: the graceful stop finished.
    assert process.stdout is not None
    output = process.stdout.read()
    assert "app_stopped" in output
    # The app is built once per start: one warning, even with the reloader's two processes.
    assert output.count("sentry_disabled") == 1


def test_production_check_failure_stops_the_process() -> None:
    result = start(
        VALID | {"CONCERT_CORE_ENVIRONMENT": "production", "CONCERT_CORE_DOCS_ENABLED": "true"}
    )

    assert result.returncode == 1
    assert "CONCERT_CORE_DOCS_ENABLED" in result.stderr


@pytest.mark.parametrize(
    ("env", "named", "not_shown"),
    [
        # Missing required settings.
        ({"CONCERT_CORE_RELEASE": "abc123"}, "CONCERT_CORE_ENVIRONMENT", None),
        ({"CONCERT_CORE_ENVIRONMENT": "test"}, "CONCERT_CORE_RELEASE", None),
        (
            {k: v for k, v in VALID.items() if k != "CONCERT_CORE_DATABASE_PASSWORD"},
            "CONCERT_CORE_DATABASE_PASSWORD",
            None,
        ),
        # Malformed values: the bad value itself is never printed (it could be a secret).
        (
            VALID | {"CONCERT_CORE_ENVIRONMENT": "prod-ish-value"},
            "CONCERT_CORE_ENVIRONMENT",
            "prod-ish-value",
        ),
        (
            VALID | {"CONCERT_CORE_ENVIRONMENT": "Production"},
            "CONCERT_CORE_ENVIRONMENT",
            "Production",
        ),
        (VALID | {"CONCERT_CORE_PORT": "eighty-eighty"}, "CONCERT_CORE_PORT", "eighty-eighty"),
        # A pool of no threads would hang every blocking call.
        (VALID | {"CONCERT_CORE_THREAD_POOL_SIZE": "0"}, "CONCERT_CORE_THREAD_POOL_SIZE", None),
    ],
)
def test_bad_setting_stops_the_process_and_names_it(
    env: dict[str, str], named: str, not_shown: str | None
) -> None:
    result = start(env)

    assert result.returncode == 1
    assert named in result.stderr
    if not_shown is not None:
        assert not_shown not in result.stderr
