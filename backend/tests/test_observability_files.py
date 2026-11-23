"""The collector's config and the observability services of Compose are read as data.

(3.26, low-level 7, ticket 07-01.) What the collector does with a span or a log line is shown by
running it (the ticket's app run). These tests keep the config from losing the parts that run
proved: the memory limit first, the personal-data delete, the 429 drop, batching last, and no
value of the local stack inside the production config.
"""

import re
from pathlib import Path
from typing import Any

import pytest
import yaml

ROOT = Path(__file__).resolve().parent.parent.parent
COLLECTOR = ROOT / "observability" / "collector" / "config.yaml"
COMPOSE = ROOT / "docker-compose.yml"
OBSERVABILITY_SERVICES = ["lgtm", "collector"]


def collector_config() -> dict[str, Any]:
    config: dict[str, Any] = yaml.safe_load(COLLECTOR.read_text())
    return config


def service(name: str) -> dict[str, Any]:
    services: dict[str, dict[str, Any]] = yaml.safe_load(COMPOSE.read_text())["services"]
    return services[name]


def pipeline(name: str) -> dict[str, list[str]]:
    pipelines: dict[str, dict[str, list[str]]] = collector_config()["service"]["pipelines"]
    return pipelines[name]


@pytest.mark.parametrize("name", ["traces", "metrics", "logs"])
def test_a_pipeline_starts_with_the_memory_limit_and_ends_with_batching(name: str) -> None:
    processors = pipeline(name)["processors"]

    # The memory limiter must come first or it cannot refuse data before another step holds it;
    # batch last so the exporter sends what every step before it kept.
    assert processors[0] == "memory_limiter"
    assert processors[-1] == "batch"


@pytest.mark.parametrize("name", ["traces", "metrics", "logs"])
def test_every_pipeline_removes_personal_attributes_before_it_batches(name: str) -> None:
    assert "attributes/personal_data" in pipeline(name)["processors"]


def test_the_traces_pipeline_decides_what_to_drop_after_the_personal_data_is_gone() -> None:
    assert pipeline("traces")["processors"] == [
        "memory_limiter",
        "attributes/personal_data",
        "tail_sampling",
        "batch",
    ]


@pytest.mark.parametrize(
    ("key", "removed"),
    [
        ("enduser.id", True),
        ("enduser.role", True),
        ("http.request.header.authorization", True),
        ("http.request.header.cookie", True),
        ("url.query", True),
        ("url.path", True),
        ("user.email", True),
        ("http.route", False),
        ("http.request.method", False),
        ("http.response.status_code", False),
        ("url.scheme", False),
        ("http.request.header", False),
        ("myenduser.id", False),
        ("url.query_extra", False),
        ("user.email.domain", False),
    ],
)
def test_the_personal_data_pattern_removes_exactly_the_listed_keys(key: str, removed: bool) -> None:
    actions = collector_config()["processors"]["attributes/personal_data"]["actions"]

    assert [action["action"] for action in actions] == ["delete"]
    assert bool(re.search(actions[0]["pattern"], key)) is removed


def test_only_a_refusal_with_no_route_is_dropped() -> None:
    policies = collector_config()["processors"]["tail_sampling"]["policies"]

    drop = policies[0]
    assert drop["type"] == "drop"
    conditions = drop["drop"]["drop_sub_policy"]
    refused_with_no_route = (
        'span.attributes["http.response.status_code"] == 429'
        ' and span.attributes["http.route"] == nil'
    )
    assert [condition["ottl_condition"]["span"] for condition in conditions] == [
        [refused_with_no_route]
    ]
    # Everything else is kept: with no policy that samples it, tail sampling drops every other
    # trace.
    assert [policy["type"] for policy in policies[1:]] == ["always_sample"]


def test_the_local_stack_is_named_only_by_the_exporter() -> None:
    config = collector_config()

    # Production changes only the exporter (3.26): the pipelines name an exporter, never the host.
    assert config["exporters"]["otlp_http/lgtm"]["endpoint"] == "http://lgtm:4318"
    assert list(config["exporters"]) == ["otlp_http/lgtm"]
    for name in ["traces", "metrics", "logs"]:
        assert pipeline(name)["exporters"] == ["otlp_http/lgtm"]


def test_no_secret_is_written_in_the_config() -> None:
    text = COLLECTOR.read_text()

    # A secret reaches the collector from the environment (`${env:NAME}`), never as text in the file
    # (3.24).
    assert not re.search(r"(?i)password:\s*(?!\$\{env:)\S", text)


@pytest.mark.parametrize("name", OBSERVABILITY_SERVICES)
def test_an_observability_image_is_pinned_to_an_exact_version(name: str) -> None:
    image: str = service(name)["image"]

    assert re.fullmatch(r"[\w./-]+:\d+\.\d+\.\d+", image)


@pytest.mark.parametrize("name", OBSERVABILITY_SERVICES)
def test_an_observability_service_runs_only_in_its_own_profile(name: str) -> None:
    # The Grafana image is 3.6 GB: CI's `up` and the browser tests must not pull it.
    assert service(name)["profiles"] == ["observability"]


@pytest.mark.parametrize("name", OBSERVABILITY_SERVICES)
def test_every_published_port_of_an_observability_service_is_on_localhost(name: str) -> None:
    ports = service(name)["ports"]

    assert ports
    assert all(port.startswith("127.0.0.1:") for port in ports)


def test_the_grafana_stack_keeps_no_volume_in_development() -> None:
    assert "volumes" not in service("lgtm")


def test_the_collector_has_a_memory_limit_and_reads_docker_s_log_files() -> None:
    collector = service("collector")

    assert collector["mem_limit"] == "512m"
    assert "/var/lib/docker/containers:/var/lib/docker/containers:ro" in collector["volumes"]


def test_the_app_waits_for_the_collector_only_when_it_runs() -> None:
    # Started after the collector, its first log lines are read from the start of the file (the file
    # log receiver reads a file it finds later from the beginning); and without the profile the app
    # still starts.
    depends_on = service("api")["depends_on"]
    assert depends_on["collector"] == {"condition": "service_started", "required": False}


@pytest.mark.parametrize(
    "name", ["postgres", "kept-store", "cache-store", "api", "web", "edge", "lgtm", "collector"]
)
def test_every_service_logs_the_name_of_its_compose_service(name: str) -> None:
    # Docker's log file name holds only the container ID; this label puts the service name on each
    # line.
    logging = service(name)["logging"]

    assert logging["driver"] == "json-file"
    assert logging["options"]["labels"] == "com.docker.compose.service"
