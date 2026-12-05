"""The stores are private by their Compose service (3.11, ticket 05-01).

A store's reachability is a property of `docker-compose.yml`, so the file is read as data. What the
running servers do (nothing on disk, a password) is tested in `test_stores.py`.
"""

import subprocess
import sys
import time
from pathlib import Path
from typing import Any

import pytest
import yaml
from pytest_httpserver import HTTPServer

from src.core import celery_app

COMPOSE = Path(__file__).resolve().parent.parent.parent / "docker-compose.yml"
PRODUCTION = COMPOSE.with_name("docker-compose.production.yml")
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


JOB_PROCESSES = {"worker": "general", "worker-critical": "critical", "scheduler": "scheduler"}


@pytest.mark.parametrize(("name", "role"), JOB_PROCESSES.items())
def test_a_job_process_is_python_as_pid_1_started_in_exec_form(name: str, role: str) -> None:
    # 3.14: a shell wrapper swallows SIGTERM and the stop ends in a kill. A list is Docker's exec
    # form; a string would run under `sh -c`.
    assert service(name)["command"] == ["python", "-m", "src.worker", role]
    assert "entrypoint" not in service(name)


@pytest.mark.parametrize(("name", "role"), JOB_PROCESSES.items())
def test_a_job_process_health_check_is_the_ping_for_its_role(name: str, role: str) -> None:
    check = service(name)["healthcheck"]

    assert check["test"] == ["CMD", "python", "-m", "src.worker", "ping", role]
    # The ping itself waits 5 s for an answer: the check's own limit sits above it.
    assert int(check["timeout"].removesuffix("s")) > 5
    assert check["retries"] == 3


@pytest.mark.parametrize("name", JOB_PROCESSES)
def test_a_job_process_stop_wait_is_above_the_longest_task_limit(name: str) -> None:
    # A warm stop (3.14): the running task is allowed to finish, so Docker waits longer than the
    # longest task time limit (2 minutes, 3.14) before it kills the container.
    wait = int(service(name)["stop_grace_period"].removesuffix("s"))

    assert celery_app.MAX_TASK_TIME_LIMIT_SECONDS == 120
    assert wait > celery_app.MAX_TASK_TIME_LIMIT_SECONDS
    assert wait == 150


@pytest.mark.parametrize("name", JOB_PROCESSES)
def test_a_job_process_does_not_remap_sigterm(name: str) -> None:
    # `REMAP_SIGTERM=SIGQUIT` would turn the stop into Celery's soft shutdown, which always waits
    # its whole window once a task runs (scratch run S1 of group 15): workers stop warm.
    assert "REMAP_SIGTERM" not in (service(name).get("environment") or {})


@pytest.mark.parametrize("compose", [COMPOSE, PRODUCTION])
def test_the_job_processes_and_the_api_are_restarted_when_they_turn_unhealthy(
    compose: Path,
) -> None:
    services: dict[str, dict[str, Any]] = yaml.safe_load(compose.read_text())["services"]

    labelled = {
        name for name, item in services.items() if item.get("labels", {}).get("autoheal") == "true"
    }

    # The API since 17-14 (F2 of the failure runs): its check fails only when it stops answering.
    assert labelled == {*JOB_PROCESSES, "api"}


def api_check(compose: Path) -> dict[str, Any]:
    services: dict[str, dict[str, Any]] = yaml.safe_load(compose.read_text())["services"]
    check: dict[str, Any] = services["api"]["healthcheck"]
    return check


def run_api_check(compose: Path, base_url: str) -> int:
    """The check's own command, pointed at a stand-in for the copy."""
    test = api_check(compose)["test"]
    assert test[:3] == ["CMD", "python", "-c"]
    code = test[3].replace("http://127.0.0.1:8000", base_url)
    return subprocess.run([sys.executable, "-c", code], timeout=10, check=False).returncode


@pytest.mark.parametrize("compose", [COMPOSE, PRODUCTION])
@pytest.mark.parametrize("status", [200, 503])
def test_an_api_copy_that_answers_is_alive(
    compose: Path, status: int, httpserver: HTTPServer
) -> None:
    # A 503 is the database down or a deploy's drain: restarting the copy would help neither.
    httpserver.expect_request("/api/health").respond_with_data("{}", status=status)

    assert run_api_check(compose, httpserver.url_for("").rstrip("/")) == 0


@pytest.mark.parametrize("compose", [COMPOSE, PRODUCTION])
def test_an_api_copy_that_stays_silent_is_unhealthy(compose: Path, hung_port: int) -> None:
    started = time.monotonic()

    assert run_api_check(compose, f"http://127.0.0.1:{hung_port}") != 0
    # Its own 3 s limit, under Docker's timeout for the check.
    assert 2.5 < time.monotonic() - started < 6


@pytest.mark.parametrize("compose", [COMPOSE, PRODUCTION])
def test_a_silent_api_copy_turns_unhealthy_within_about_10_s(compose: Path) -> None:
    check = api_check(compose)

    # Two misses, not three (17-14): a frozen copy took 34 s from the freeze to its restart.
    assert (check["interval"], check["timeout"], check["retries"]) == ("5s", "4s", 2)


def test_autoheal_is_pinned_by_version_and_digest_and_is_the_only_job_helper_with_the_socket() -> (
    None
):
    services: dict[str, dict[str, Any]] = yaml.safe_load(COMPOSE.read_text())["services"]
    socket = "/var/run/docker.sock"

    assert services["autoheal"]["image"].startswith("willfarrell/autoheal:1.2.0@sha256:")
    holders = {
        name
        for name, item in services.items()
        if any(str(volume).startswith(socket) for volume in item.get("volumes", []))
    }
    # The collector reads the container metrics through it too (low-level 7).
    assert holders == {"autoheal", "collector"}


def test_the_one_shot_bucket_service_is_not_part_of_up() -> None:
    # `up --wait` exits 1 for a container that ran and ended with 0 when nothing depends on it
    # (docker/compose#10596), and the app never depends on the Poster store (3.14). So the service
    # sits behind a profile and `task up` runs it as a step of its own, as it does `task migrate`.
    assert service("posters-bucket")["profiles"] == ["setup"]
    up = yaml.safe_load((COMPOSE.parent / "Taskfile.yml").read_text())["tasks"]["up"]["cmds"]
    assert up[-1] == "docker compose run --rm posters-bucket"
