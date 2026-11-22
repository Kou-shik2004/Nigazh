"""The stores are private by their Compose service (3.11, ticket 05-01).

A store's reachability is a property of `docker-compose.yml`, so the file is read as data. What the
running servers do (nothing on disk, a password) is tested in `test_stores.py`.
"""

from pathlib import Path
from typing import Any

import pytest
import yaml

COMPOSE = Path(__file__).resolve().parent.parent.parent / "docker-compose.yml"
STORES = ["kept-store", "cache-store"]


def service(name: str) -> dict[str, Any]:
    services: dict[str, dict[str, Any]] = yaml.safe_load(COMPOSE.read_text())["services"]
    return services[name]


@pytest.mark.parametrize("name", STORES)
def test_a_store_is_published_to_localhost_only(name: str) -> None:
    ports = service(name)["ports"]

    # One published port (Redis Insight in development), and its host side is the loopback address.
    assert len(ports) == 1
    assert ports[0].startswith("127.0.0.1:")


@pytest.mark.parametrize("name", STORES)
def test_a_store_stays_on_the_compose_network(name: str) -> None:
    # `network_mode: host` would put the store on the machine's own addresses.
    assert "network_mode" not in service(name)
    assert "networks" not in service(name)


def test_each_store_has_a_password_of_its_own() -> None:
    passwords = []
    for name in STORES:
        command: list[str] = service(name)["command"]
        passwords.append(command[command.index("--requirepass") + 1])

    assert passwords == [
        "${CONCERT_CORE_STORE_PASSWORD:?set CONCERT_CORE_STORE_PASSWORD in .env}",
        "${CONCERT_CORE_CACHE_PASSWORD:?set CONCERT_CORE_CACHE_PASSWORD in .env}",
    ]
