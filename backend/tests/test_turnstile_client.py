"""The Turnstile client is built once in the lifespan from the settings (12-01, low-level 6)."""

import dataclasses
import json

from asgi_lifespan import LifespanManager
from structlog.testing import capture_logs

from src import main
from tests.support import make_settings, queue_settings


async def test_the_lifespan_builds_the_client_from_settings_and_closes_it() -> None:
    queue = queue_settings(
        turnstile_url="https://turnstile.example.test/siteverify",
        turnstile_connect_timeout_seconds=0.7,
        turnstile_timeout_seconds=1.3,
        turnstile_hostname="seats.example.test",
    )
    app = main.create_app(dataclasses.replace(make_settings(), queue=queue))
    with capture_logs() as logs:
        async with LifespanManager(app):
            http = app.state.turnstile.http
            assert not http.is_closed
            assert (http.timeout.connect, http.timeout.read) == (0.7, 1.3)

    assert http.is_closed
    ready = [line for line in logs if line["event"] == "turnstile_ready"]
    assert ready == [
        {
            "event": "turnstile_ready",
            "log_level": "info",
            "url": "https://turnstile.example.test/siteverify",
            "hostname": "seats.example.test",
            "connect_timeout_seconds": 0.7,
            "total_timeout_seconds": 1.3,
        }
    ]
    assert "example-not-a-real-turnstile-secret" not in json.dumps(logs)
