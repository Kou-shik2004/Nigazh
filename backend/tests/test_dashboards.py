"""The two dashboards and the provisioning that loads them, read as data (ticket 07-05).

What a panel shows is proved by running the stack (the ticket's app run). These tests keep a file
from losing what that run proved: the data sources as variables (Grafana Cloud's differ), only
metrics that exist, the failed requests' latency apart, and the files loaded with no click.
"""

import json
import re
from pathlib import Path
from typing import Any

import pytest
import yaml

from tests.test_observability_files import ROOT, collector_config, service

GRAFANA = ROOT / "observability" / "grafana"
DASHBOARDS = GRAFANA / "dashboards"
PROVIDER = GRAFANA / "provisioning" / "dashboards.yaml"
TELEMETRY = ROOT / "backend" / "src" / "core" / "telemetry.py"
# The folder Grafana reads inside the image, and the provider file it is read through.
MOUNTED_DASHBOARDS = "/otel-lgtm/dashboards/concert"
PROVIDER_IN_IMAGE = "/otel-lgtm/grafana/conf/provisioning/dashboards/concert.yaml"

DASHBOARD_FILES = [
    pytest.param("overview", "concert-overview", "Overview", id="overview"),
    pytest.param(
        "server-and-stores", "concert-server-and-stores", "Server and stores", id="server"
    ),
    pytest.param("jobs", "concert-jobs", "Jobs", id="jobs"),
    pytest.param("the-sale", "concert-the-sale", "The sale", id="sale"),
    pytest.param("browser", "concert-browser", "Browser", id="browser"),
]


# The metrics of the collector's receivers that Prometheus holds with the config as it is (the ones
# it leaves on), read from the local stack on 23 Nov 2026 (ticket 07-06). A name read anywhere else
# is a typo or a metric that is switched off, and Prometheus would answer it with nothing.
RECEIVER_METRICS = {
    "container_cpu_utilization_ratio",
    "container_memory_percent_ratio",
    "container_memory_usage_limit_bytes",
    "container_memory_usage_total_bytes",
    "redis_clients_connected",
    "redis_commands_per_second",
    "redis_connections_rejected_total",
    "redis_cpu_time_seconds_total",
    "redis_keys_evicted_total",
    "redis_keyspace_hits_total",
    "redis_keyspace_misses_total",
    "redis_maxmemory_bytes",
    "redis_memory_used_bytes",
    "system_cpu_logical_count",
    "system_cpu_utilization_ratio",
    "system_filesystem_inodes_usage",
    "system_filesystem_usage_bytes",
    "system_filesystem_utilization_ratio",
    "system_memory_usage_bytes",
    "system_memory_utilization_ratio",
}
RECEIVER_METRIC_NAME = r"\b((?:redis|system|container)_[a-z0-9_]+)"


def dashboard(name: str) -> dict[str, Any]:
    loaded: dict[str, Any] = json.loads((DASHBOARDS / f"{name}.json").read_text())
    return loaded


def panels(name: str) -> list[dict[str, Any]]:
    found: list[dict[str, Any]] = dashboard(name)["panels"]
    return found


def expressions(name: str) -> list[str]:
    """Every query text of a dashboard's panels."""
    return [
        target[key]
        for panel in panels(name)
        for target in panel.get("targets", [])
        for key in ("expr", "expression")
        if key in target
    ]


def every_expression() -> list[str]:
    return [
        expr for name in ("overview", "server-and-stores", "jobs") for expr in expressions(name)
    ]


def app_metrics() -> set[str]:
    """The names Prometheus holds for the metrics the code makes: the OpenTelemetry name with dots
    as underscores, `_total` on a counter, the unit `s` as `_seconds` and the three series of a
    histogram. FastAPI's own request histogram is named in the `View` that shapes it."""
    source = TELEMETRY.read_text()
    names = {f"http_server_request_duration_seconds_{part}" for part in ("bucket", "count", "sum")}
    assert 'instrument_name="http.server.request.duration"' in source
    for kind, name, rest in re.findall(
        r'create_(counter|up_down_counter|histogram|gauge|observable_gauge)\(\s*"([^"]+)"(.*?)\n\)',
        source,
        re.DOTALL,
    ):
        base = name.replace(".", "_")
        unit = re.search(r'unit="([^"]*)"', rest)
        if kind == "counter":
            names.add(f"{base}_total")
        elif kind == "histogram":
            assert unit is not None
            assert unit.group(1) == "s"
            names |= {f"{base}_seconds_{part}" for part in ("bucket", "count", "sum")}
        else:
            names.add(base)
    return names


def switched_off_receiver_metrics() -> set[str]:
    """The Prometheus name starts of the receiver metrics that the collector's config turns off."""
    off: set[str] = set()

    def walk(node: Any) -> None:
        if not isinstance(node, dict):
            return
        for key, value in node.items():
            if isinstance(value, dict) and value.get("enabled") is False and "." in key:
                off.add(key.replace(".", "_"))
            walk(value)

    walk(collector_config()["receivers"])
    return off


@pytest.mark.parametrize(("name", "uid", "title"), DASHBOARD_FILES)
def test_a_dashboard_file_has_its_fixed_identity(name: str, uid: str, title: str) -> None:
    loaded = dashboard(name)

    # A fixed UID, so a link to it and a later upload to Grafana Cloud name the same dashboard.
    assert (loaded["uid"], loaded["title"]) == (uid, title)
    assert loaded["id"] is None
    assert len(loaded["panels"]) >= 6


def test_every_app_metric_a_panel_reads_is_one_the_code_makes() -> None:
    known = app_metrics()
    read = {
        token
        for expr in every_expression()
        for token in re.findall(r"\b((?:concert|http_server)_[a-z0-9_]+)", expr)
    }

    assert read
    assert read <= known, sorted(read - known)


def test_the_code_makes_every_metric_the_dashboards_were_planned_around() -> None:
    # The list the extraction reads is not empty by accident: a regex that stopped matching would
    # make the test above pass for ever.
    known = app_metrics()

    assert {
        "concert_db_pool_size",
        "concert_store_errors_total",
        "concert_health_failed_total",
        "http_server_request_duration_seconds_bucket",
        # The Jobs row (low-level 7), literal: a renamed metric must break this test.
        "concert_tasks_total",
        "concert_jobs_queue_length",
        "concert_jobs_queue_oldest_age_seconds",
        "concert_jobs_workers_answering",
        "concert_jobs_finder_last_run_seconds",
        "concert_jobs_finder_every_seconds",
        # The email panel and "Emails piling up" (10-06).
        "concert_emails_outbox",
        "concert_emails_daily_cap",
        # "Refunds need the Admin" (13-05), as Prometheus named it on the local stack (28 Nov).
        "concert_refunds_need_admin",
        # The Razorpay panels of Server and stores (09-09).
        "concert_breaker_state",
        "concert_outside_call_duration_seconds_bucket",
        "concert_outside_call_duration_seconds_count",
        # The sale (12-10), as Prometheus named them on the local stack (28 Nov): an up-down
        # counter has no `_total`.
        "concert_queue_waiting",
        "concert_queue_inside",
        "concert_queue_admitted_total",
        "concert_reservations_total",
        "concert_payments_total",
        "concert_seats_booked_total",
        "concert_sse_connections",
        "concert_sse_messages_total",
    } <= known


def test_no_expression_puts_a_label_selector_after_a_function_call() -> None:
    # `max(last_over_time(x[2m]){group="a"})` is not PromQL: the selector goes on the metric,
    # before the range. The Jobs dashboard's first draft had it, and nothing else read the text.
    assert [expr for expr in every_expression() if re.search(r"\)\s*\{", expr)] == []


def test_every_receiver_metric_a_panel_reads_is_one_the_stack_holds() -> None:
    read = {
        token for expr in every_expression() for token in re.findall(RECEIVER_METRIC_NAME, expr)
    }

    assert read
    assert read <= RECEIVER_METRICS, sorted(read - RECEIVER_METRICS)


def test_no_panel_reads_a_metric_the_collector_switches_off() -> None:
    off = switched_off_receiver_metrics()
    read = {
        token
        for expr in every_expression()
        for token in re.findall(r"\b((?:redis|system|container)_[a-z0-9_]+)", expr)
    }

    assert off
    assert read
    assert [token for token in read if any(token.startswith(start) for start in off)] == []


@pytest.mark.parametrize(("name", "uid", "title"), DASHBOARD_FILES)
def test_a_data_source_is_a_variable_never_a_fixed_uid(name: str, uid: str, title: str) -> None:
    loaded = dashboard(name)
    sources = [panel["datasource"] for panel in loaded["panels"] if "datasource" in panel]
    sources += [
        target["datasource"]
        for panel in loaded["panels"]
        for target in panel.get("targets", [])
        if "datasource" in target
    ]
    variables = {item["name"]: item for item in loaded["templating"]["list"]}

    assert sources
    assert all(source["uid"].startswith("${") for source in sources)
    # Every variable a panel names is a data source variable of this dashboard.
    used = {source["uid"].removeprefix("${").removesuffix("}") for source in sources}
    assert used <= variables.keys()
    assert all(variables[name]["type"] == "datasource" for name in used)


def test_the_overview_keeps_the_latency_of_failed_requests_apart_from_the_rest() -> None:
    quantiles = [expr for expr in expressions("overview") if "histogram_quantile" in expr]

    assert any('http_response_status_code=~"5.."' in expr for expr in quantiles)
    assert any('http_response_status_code!~"5.."' in expr for expr in quantiles)


def test_the_overview_shows_the_log_lines_of_errors_from_loki() -> None:
    logs = [panel for panel in panels("overview") if panel["type"] == "logs"]

    assert len(logs) == 1
    assert logs[0]["datasource"]["type"] == "loki"


def test_the_dashboards_are_loaded_from_the_repo_when_grafana_starts() -> None:
    provider = yaml.safe_load(PROVIDER.read_text())["providers"][0]
    volumes = service("lgtm")["volumes"]

    assert provider["type"] == "file"
    assert provider["options"]["path"] == MOUNTED_DASHBOARDS
    # Reviewed in git, not edited in the browser: the file is the only copy (low-level 7).
    assert provider["allowUiUpdates"] is False
    assert f"./observability/grafana/dashboards:{MOUNTED_DASHBOARDS}:ro" in volumes
    assert f"./observability/grafana/provisioning/dashboards.yaml:{PROVIDER_IN_IMAGE}:ro" in volumes


def test_only_the_dashboard_files_are_in_the_folder_grafana_reads() -> None:
    assert sorted(Path(file).name for file in DASHBOARDS.iterdir()) == [
        # 14-01.
        "browser.json",
        "jobs.json",
        "overview.json",
        "server-and-stores.json",
        # 12-10.
        "the-sale.json",
    ]


def test_the_jobs_dashboard_shows_the_queues_the_workers_the_outcomes_and_the_finders() -> None:
    titles = [panel["title"] for panel in panels("jobs")]

    assert titles == [
        "Workers answering, general",
        "Workers answering, critical",
        "Tasks waiting now",
        "Oldest waiting task",
        "Tasks waiting, per queue",
        "Oldest waiting task, per queue",
        "Task outcomes, per task, every 5 minutes",
        "Finders: time since the last run",
        "Emails today against the cap",
        "Money check: broken rows, last run",
    ]


def test_the_email_panel_reads_todays_sent_count_against_the_cap_setting() -> None:
    """Low-level 7, Jobs row: today's email count against the cap (10-06). The cap comes from
    the app's setting, never a 300 written into the panel."""
    [panel] = [item for item in panels("jobs") if item["title"] == "Emails today against the cap"]
    queries = " ".join(target["expr"] for target in panel["targets"])

    assert 'concert_emails_outbox{count="sent_today"}' in queries
    # The other part of "Emails piling up", so the runbook's first check can be read here.
    assert 'concert_emails_outbox{count="unsent"}' in queries
    assert "concert_emails_daily_cap" in queries
    assert "300" not in json.dumps(panel)


def test_each_workers_panel_reads_its_own_kind() -> None:
    [general, critical] = [
        target["expr"] for panel in panels("jobs")[:2] for target in panel["targets"]
    ]

    assert 'workers_answering{group="general"}' in general
    assert 'workers_answering{group="critical"}' in critical


def test_server_and_stores_shows_the_razorpay_breaker_and_its_calls() -> None:
    """Low-level 7 (Server and stores: breaker state) and 09-09: the state, and Razorpay's
    call duration and outcome, each read for Razorpay only."""
    found = {panel["title"]: panel for panel in panels("server-and-stores")}
    state = found["Razorpay breaker"]
    duration = found["Razorpay call duration"]
    outcome = found["Razorpay calls by outcome"]

    assert [t["expr"] for t in state["targets"]] == [
        'max(last_over_time(concert_breaker_state{client="razorpay"}[2m]))'
    ]
    mappings = state["fieldConfig"]["defaults"]["mappings"][0]["options"]
    assert {key: item["text"] for key, item in mappings.items()} == {
        "0": "closed",
        "1": "half-open",
        "2": "open: payments paused",
    }
    assert [t["expr"] for t in duration["targets"]] == [
        f"histogram_quantile({q}, sum by (le) (rate("
        'concert_outside_call_duration_seconds_bucket{client="razorpay"}[$__rate_interval])))'
        for q in ("0.5", "0.95")
    ]
    assert [t["expr"] for t in outcome["targets"]] == [
        "sum by (outcome) (increase("
        'concert_outside_call_duration_seconds_count{client="razorpay"}[$__rate_interval]))'
    ]
    # A fresh start has made no call yet: the panels say so instead of drawing nothing.
    assert duration["fieldConfig"]["defaults"]["noValue"] == "No Razorpay call yet"
    assert outcome["fieldConfig"]["defaults"]["noValue"] == "No Razorpay call yet"


def test_no_request_time_panel_counts_the_live_streams() -> None:
    # A stream is one request for as long as the page is open: an hour in a p95 would hide every
    # real answer time (11-01).
    timed = [
        expr for expr in every_expression() if "http_server_request_duration_seconds_bucket" in expr
    ]
    assert timed
    assert [expr for expr in timed if counts_streams(expr)] == []


def counts_streams(expr: str) -> bool:
    """True unless the query leaves the streams out, or names each route it reads (the target
    panels of 17-12) and none is a stream or a pattern."""
    if 'http_route!~".*/stream"' in expr:
        return False
    named = re.findall(r'http_route=~?"((?:[^"\\]|\\.)*)"', expr)
    paths = [path for matcher in named for path in matcher.split("|")]
    return not paths or any(
        not path.startswith("/api/v1/") or path.endswith("/stream") or "*" in path for path in paths
    )


# The sale (12-10; low-level 7, the sale row): each panel and the query it reads, literal. The
# queue's numbers are reported by every app copy alike (the once-a-second let-in), so they are the
# highest copy's, never a sum; the streams are each copy's own, so they are added up.
SALE_PANELS = {
    "Waiting, per Show": 'max by (show) (last_over_time(concert_queue_waiting{show=~"$show"}[2m]))',
    "Inside, per Show": 'max by (show) (last_over_time(concert_queue_inside{show=~"$show"}[2m]))',
    "Let in a minute, per Show": (
        'sum by (show) (rate(concert_queue_admitted_total{show=~"$show"}[$__rate_interval])) * 60'
    ),
    "Reservations, by result": (
        "sum by (result) (increase(concert_reservations_total[$__rate_interval]))"
    ),
    "Payments, by status": "sum by (status) (increase(concert_payments_total[$__rate_interval]))",
    "Seats booked": "sum(increase(concert_seats_booked_total[$__rate_interval]))",
    "Live streams open": "sum by (stream) (last_over_time(concert_sse_connections[2m]))",
    "Stream messages a second": (
        "sum by (stream) (rate(concert_sse_messages_total[$__rate_interval]))"
    ),
}
# 17-05: k6's results beside the app's own, on one time axis (3.26).
LOAD_TEST_PANELS = {
    "Load test: requests a second": ["sum by (route) (rate(k6_http_reqs_total[$__rate_interval]))"],
    "Load test: time per request": [
        "max by (route) (k6_http_req_duration_p95)",
        "max by (route) (k6_http_req_duration_p99)",
    ],
    "Load test: virtual users": ["sum(k6_vus)"],
    "Load test: dropped iterations": [
        "sum(increase(k6_dropped_iterations_total[$__rate_interval]))"
    ],
}


def test_the_sale_shows_each_panel_of_its_row_with_its_query() -> None:
    found = {
        panel["title"]: [target["expr"] for target in panel["targets"]]
        for panel in panels("the-sale")
    }

    assert found == {title: [expr] for title, expr in SALE_PANELS.items()} | LOAD_TEST_PANELS


def test_the_sale_picks_shows_from_the_queues_that_report() -> None:
    [show] = [
        item for item in dashboard("the-sale")["templating"]["list"] if item["name"] == "show"
    ]

    assert show["query"]["query"] == "label_values(concert_queue_waiting, show)"
    assert (show["multi"], show["includeAll"], show["allValue"]) == (True, True, ".*")


def test_the_browser_dashboard_shows_each_web_vital_at_p75_against_its_target() -> None:
    # Frontend design 9: LCP 2.5 s, INP 200 ms, CLS 0.1 at p75, mobile and desktop apart.
    targets = {"lcp": 2500, "inp": 200, "cls": 0.1}
    for vital, target in targets.items():
        (panel,) = [p for p in panels("browser") if p["title"] == f"{vital.upper()} p75 per page"]
        (query,) = panel["targets"]

        assert query["expr"].startswith("quantile_over_time(0.75, ")
        assert f"| unwrap {vital} " in query["expr"]
        assert "by (page_url, browser_mobile)" in query["expr"]
        assert panel["fieldConfig"]["defaults"]["thresholds"]["steps"][-1]["value"] == target


def test_the_browser_dashboard_reads_only_what_the_browser_sent() -> None:
    queries = expressions("browser")

    assert queries
    # The app's name in `lib/faro-sdk.ts`; the collector turns it into the service name.
    assert all('{service_name="browser"}' in query for query in queries)
