"""`python -m src`: read the settings once, then serve (the container's command).

Uvicorn is started from here rather than from its command line so the port and the environment
come from our settings, and this process is the container's PID 1 that receives SIGTERM (3.14).
"""

import sys
from typing import Any

import uvicorn

from src import main
from src.core import config
from src.core import logging as core_logging

# Uvicorn flags of D11 (docs/design/low-level/03-request-pipeline.md, Edge and server settings).
SERVER_OPTIONS: dict[str, Any] = {
    # Inside the container; Compose publishes the port on 127.0.0.1 only (low-level 5).
    "host": "0.0.0.0",  # noqa: S104
    "server_header": False,
    # The app reads the client IP itself (standard 04, Proxies and the client IP).
    "proxy_headers": False,
    # Above Nginx's upstream idle time of 60 s: Uvicorn never closes a connection Nginx reuses.
    "timeout_keep_alive": 65,
    # Covers the longest request (30 s) and sits under the container's 40 s stop grace.
    "timeout_graceful_shutdown": 35,
    # Our access-log middleware writes the one access line; our logging setup handles every record.
    "access_log": False,
    "log_config": None,
}


def main_() -> int:
    try:
        settings = config.load_settings()
        reload = settings.core.environment is config.Environment.DEVELOPMENT
        # With reload, the child process builds the app (build_app); building it here too would
        # start every client twice. The production check never applies in development.
        app = None if reload else main.create_app(settings)
    except config.SettingsError as error:
        for line in error.lines:
            print(f"Setting {line}", file=sys.stderr)
        return 1

    if app is None:
        # The reloader's own lines go through the same log setup as the app's.
        core_logging.configure_logging(settings.core, service="api")
        uvicorn.run(
            "src.main:build_app",
            factory=True,
            reload=True,
            reload_dirs=["src"],
            port=settings.core.port,
            **SERVER_OPTIONS,
        )
    else:
        uvicorn.run(app, port=settings.core.port, **SERVER_OPTIONS)
    return 0


if __name__ == "__main__":
    sys.exit(main_())
