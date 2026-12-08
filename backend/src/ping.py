"""`python -m src.ping general|critical|scheduler`: a job container's health check (3.14).

It asks this machine's node of the role whether it answers, through the broker. It imports only
Celery and the standard library: the same ping sent by the worker runner loaded every setting and
client, 18 CPU-seconds and 167 MB a run, three runs every 30 s, and emptied the production server's
CPU credits (8 Dec, `.scratch/cpu-credits/`). This one: about 2.5 CPU-seconds and 49 MB.
Celery 5.8 plans a built-in liveness file (celery/celery#10977); it replaces this when released.
"""

import os
import socket
import sys
from urllib.parse import quote, urlsplit

from celery import Celery

# Each role's node name before the `@`: what the worker runner starts and what this asks.
NODES = {"general": "general", "critical": "critical", "scheduler": "celerybeat"}

# How long the check waits for the answer: above the library's 1 s, because the check shares the
# machine with a busy pool.
PING_TIMEOUT_SECONDS = 5

# The settings the app reads (`core/config.py`, prefix `CONCERT_CORE_`), read here from the
# environment: `core/config.py` imports every area's models, the cost this command exists to avoid.
BROKER_URL = "CONCERT_CORE_BROKER_URL"
STORE_PASSWORD = "CONCERT_CORE_STORE_PASSWORD"  # noqa: S105 (a variable's name, not a password)


def broker_url(environ: dict[str, str]) -> str:
    """The broker's address with its password escaped, as `celery_app.broker_url` builds it."""
    url = urlsplit(environ[BROKER_URL])
    host = url.hostname or "localhost"
    port = url.port or 6379
    database = url.path.removeprefix("/") or "0"
    password = quote(environ[STORE_PASSWORD], safe="")
    return f"redis://:{password}@{host}:{port}/{database}"


def main(argv: list[str]) -> int:
    if len(argv) != 1 or argv[0] not in NODES:
        print(f"usage: python -m src.ping {'|'.join(NODES)}", file=sys.stderr)
        return 2
    node = f"{NODES[argv[0]]}@{socket.gethostname()}"
    app = Celery(broker=broker_url(dict(os.environ)), set_as_current=False)
    answer = app.control.inspect(destination=[node], timeout=PING_TIMEOUT_SECONDS).ping()
    return 0 if answer else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
