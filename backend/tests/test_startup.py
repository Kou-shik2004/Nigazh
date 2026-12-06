"""The process started as `python -m src` refuses to run on a missing or malformed setting."""

import os
import signal
import socket
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import httpx
import pytest

from tests.support import settings_env

BACKEND = Path(__file__).resolve().parent.parent

VALID = settings_env(release="abc123")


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
    # One access line per request, ours (01-07): Uvicorn's own access log is off.
    assert "request_finished" in output
    assert '"GET /no-such-path HTTP/1.1"' not in output


def serve(env: dict[str, str]) -> tuple[subprocess.Popen[str], int]:
    """`python -m src` on a free port, with only these settings."""
    port = free_port()
    process = subprocess.Popen(
        [sys.executable, "-m", "src"],
        cwd=BACKEND,
        env={k: v for k, v in os.environ.items() if not k.startswith("CONCERT_")}
        | env
        | {"CONCERT_CORE_PORT": str(port)},
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
    )
    return process, port


def test_a_dead_database_at_start_stops_the_process_with_a_clear_line() -> None:
    process, _ = serve(VALID | {"CONCERT_CORE_DATABASE_PORT": str(free_port())})
    output, _ = process.communicate(timeout=20)

    # Uvicorn's exit code for a failed start (uvicorn/main.py, STARTUP_FAILURE).
    assert process.returncode == 3
    assert "dependency_unreachable" in output
    assert '"dependency": "database"' in output
    assert "app_started" not in output


def test_an_open_request_finishes_after_sigterm() -> None:
    # A store that accepts and never answers: the health check waits for it, so the request is
    # still open when SIGTERM arrives.
    with socket.socket() as hung:
        hung.bind(("127.0.0.1", 0))
        hung.listen(16)
        hung_url = f"redis://127.0.0.1:{hung.getsockname()[1]}/0"
        process, port = serve(VALID | {"CONCERT_CORE_CACHE_URL": hung_url})
        try:
            deadline = time.monotonic() + 15
            while True:
                try:
                    httpx.get(f"http://127.0.0.1:{port}/no-such-path")
                    break
                except httpx.TransportError:
                    assert time.monotonic() < deadline, "the server never answered"
                    time.sleep(0.1)
            with ThreadPoolExecutor(1) as pool:
                pending = pool.submit(httpx.get, f"http://127.0.0.1:{port}/api/health", timeout=10)
                time.sleep(0.3)
                process.send_signal(signal.SIGTERM)
                response = pending.result()
        finally:
            if process.poll() is None:
                process.send_signal(signal.SIGTERM)
            output, _ = process.communicate(timeout=15)

    assert response.status_code == 200, output
    assert response.json()["status"] == "degraded", output
    assert "app_stopped" in output


def test_production_check_failure_stops_the_process() -> None:
    result = start(
        VALID | {"CONCERT_CORE_ENVIRONMENT": "production", "CONCERT_CORE_DOCS_ENABLED": "true"}
    )

    assert result.returncode == 1
    assert "CONCERT_CORE_DOCS_ENABLED" in result.stderr


def test_bad_settings_of_two_areas_are_named_at_once() -> None:
    env = {k: v for k, v in VALID.items() if k != "CONCERT_ACCOUNTS_CLERK_SECRET_KEY"}
    result = start(env | {"CONCERT_CORE_PORT": "eighty"})

    assert result.returncode == 1
    assert "Setting CONCERT_CORE_PORT" in result.stderr
    assert "Setting CONCERT_ACCOUNTS_CLERK_SECRET_KEY: Field required" in result.stderr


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
        # Each area is read: the Clerk secret key is required (3.22, P102).
        (
            {k: v for k, v in VALID.items() if k != "CONCERT_ACCOUNTS_CLERK_SECRET_KEY"},
            "CONCERT_ACCOUNTS_CLERK_SECRET_KEY: Field required",
            None,
        ),
        # The QR keys are required (3.24 D20): a ticket PDF cannot be built without them.
        (
            {k: v for k, v in VALID.items() if k != "CONCERT_BOOKINGS_QR_KEYS"},
            "CONCERT_BOOKINGS_QR_KEYS: Field required",
            None,
        ),
        # The webhook's signing secret is required (3.24 D20), and its shape is checked: a wrong
        # one would refuse every event with a 400 that Svix retries.
        (
            {k: v for k, v in VALID.items() if k != "CONCERT_ACCOUNTS_CLERK_WEBHOOK_SECRET"},
            "CONCERT_ACCOUNTS_CLERK_WEBHOOK_SECRET: Field required",
            None,
        ),
        (
            VALID | {"CONCERT_ACCOUNTS_CLERK_WEBHOOK_SECRET": "whsec_!!!not-base64!!!"},
            "CONCERT_ACCOUNTS_CLERK_WEBHOOK_SECRET",
            "not-base64",
        ),
        (
            VALID | {"CONCERT_ACCOUNTS_CLERK_WEBHOOK_SECRET": "whsec_"},
            "CONCERT_ACCOUNTS_CLERK_WEBHOOK_SECRET",
            None,
        ),
        (
            VALID | {"CONCERT_ACCOUNTS_CLERK_TIMEOUT_MS": "0"},
            "CONCERT_ACCOUNTS_CLERK_TIMEOUT_MS",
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
