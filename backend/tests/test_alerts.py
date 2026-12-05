"""The first alert rules and their runbooks, read as data (ticket 07-06; low-level 7, Alerts).

That each rule really fires is shown by running the stack (the ticket's app run). These tests keep a
file from losing what that run proved: the level, the wait and the line of each alert as the design
states them (literals below, from its table), a runbook that exists for each, and only metrics that
exist.
"""

import re
from typing import Any

import pytest
import yaml

from tests.test_dashboards import (
    RECEIVER_METRICS,
    app_metrics,
    switched_off_receiver_metrics,
)
from tests.test_observability_files import ROOT, service

ALERTS = ROOT / "observability" / "grafana" / "alerting" / "concert.yaml"
RUNBOOKS = ROOT / "docs" / "runbooks"
MOUNTED_ALERTS = "/otel-lgtm/grafana/conf/provisioning/alerting/concert.yaml"
RUNBOOK_BASE = "https://github.com/Kou-shik2004/Nigazh/blob/main/docs/runbooks"

# Low-level 7, Alerts: the level and the wait of each, and the line it fires at. The threshold is
# the word and number of the rule's last step; the two that join several numbers are written out.
# slug: (title, level, for, condition)
EXPECTED = {
    "many-errors": ("Many errors", "critical", "5m", "gt 0.02"),
    "store-down": ("Store down", "critical", "5m", "gt 0"),
    "kept-store-full": ("Kept store full", "critical", "5m", "gt 0.95"),
    "kept-store-filling": ("Kept store filling", "warning", "10m", "gt 0.8"),
    "cache-store-down": ("Cache store down", "warning", "5m", "gt 0"),
    "server-full": ("Server full", "warning", "10m", "$C > 0.9 || $D > 0.75"),
    "defences-busy": (
        "Defences busy",
        "warning",
        "1m",
        # 12-10: I, the CAPTCHA skipped in each of the last 10 minutes.
        "($C > 10 * $D && $C > 0.01667) || $G > 10 || $I > 0",
    ),
    "background-work-late": ("Background work late", "warning", "2m", "$C > 600 || $D > 0"),
    # 09-09: the design's lines (2 minutes; no worker; open for 5 minutes). Payments stuck waits
    # one more rule run, so one late reading (they come every 30 s) does not page.
    "payments-stuck": ("Payments stuck", "critical", "1m", "$C > 120 || $D < 1"),
    # The breaker's gauge is 0 closed, 1 half-open (trying again), 2 open.
    "payments-paused": ("Payments paused", "critical", "5m", "$C > 1"),
    # 10-06: more than 50 unsent for 30 minutes (the lowest reading of the 30 minutes, D), or
    # today's sent count (E) at the cap (F). One more rule run, as Payments stuck waits.
    "emails-piling-up": ("Emails piling up", "warning", "1m", "$D > 50 || $E >= $F"),
    # 17-12: the target alerts. Each query returns the burning share or 0, so the line is above 0,
    # and the short window gives the reset, so none waits (`for: 0s`, as Sloth's generated rules).
    "slo-pages-fast": ("Pages slow", "critical", "0s", "gt 0"),
    "slo-holding-fast": ("Holding a Seat slow", "critical", "0s", "gt 0"),
    "slo-joining-fast": ("Joining the queue slow", "critical", "0s", "gt 0"),
    "slo-paying-fast": ("Paying slow", "critical", "0s", "gt 0"),
    "slo-pages-slow": ("Pages slowly over target", "warning", "0s", "gt 0"),
    "slo-holding-slow": ("Holding a Seat slowly over target", "warning", "0s", "gt 0"),
    "slo-joining-slow": ("Joining the queue slowly over target", "warning", "0s", "gt 0"),
    "slo-paying-slow": ("Paying slowly over target", "warning", "0s", "gt 0"),
    # 13-05: any refund on the Admin's list, refused or stuck at Razorpay (3.7, 19 Nov). One more
    # rule run, as the other count from the scheduler.
    "refunds-need-the-admin": ("Refunds need the Admin", "warning", "1m", "gt 0"),
    # 13-11: any row the last money check found broken (C), or no run for two days (D).
    "money-and-tickets-disagree": (
        "Money and tickets disagree",
        "warning",
        "1m",
        "$C > 0 || $D > 172800",
    ),
}
RUNBOOK_HEADINGS = ["## What Buyers notice", "## Check first", "## Recover"]


def rules() -> list[dict[str, Any]]:
    loaded = yaml.safe_load(ALERTS.read_text())
    found: list[dict[str, Any]] = [rule for group in loaded["groups"] for rule in group["rules"]]
    return found


def rule(slug: str) -> dict[str, Any]:
    [found] = [item for item in rules() if item["uid"] == f"concert-{slug}"]
    return found


def condition(item: dict[str, Any]) -> str:
    """The last step of a rule, as text: a threshold's word and number, or a math expression."""
    [step] = [step for step in item["data"] if step["refId"] == item["condition"]]
    model = step["model"]
    if model["type"] == "threshold":
        evaluator = model["conditions"][0]["evaluator"]
        return f"{evaluator['type']} {evaluator['params'][0]}"
    assert model["type"] == "math"
    return str(model["expression"])


def queries(item: dict[str, Any]) -> list[str]:
    return [step["model"]["expr"] for step in item["data"] if "expr" in step["model"]]


def test_there_are_exactly_the_twenty_alerts_so_far() -> None:
    assert sorted(item["uid"] for item in rules()) == sorted(f"concert-{slug}" for slug in EXPECTED)


@pytest.mark.parametrize("slug", EXPECTED)
def test_an_alert_has_the_level_wait_and_line_of_the_design(slug: str) -> None:
    title, level, wait, line = EXPECTED[slug]
    item = rule(slug)

    assert item["title"] == title
    assert item["labels"]["severity"] == level
    assert item["for"] == wait
    assert condition(item) == line


def test_a_title_and_a_uid_are_each_used_once() -> None:
    assert len({item["title"] for item in rules()}) == len(rules())
    assert len({item["uid"] for item in rules()}) == len(rules())
    # Grafana allows 40 symbols.
    assert all(len(item["uid"]) <= 40 for item in rules())


@pytest.mark.parametrize("slug", [slug for slug in EXPECTED if not slug.startswith("slo-")])
def test_an_alert_links_a_runbook_that_exists_with_its_three_headings(slug: str) -> None:
    link = rule(slug)["annotations"]["runbook_url"]
    name = link.removeprefix(f"{RUNBOOK_BASE}/")
    page = (RUNBOOKS / name).read_text()

    assert link == f"{RUNBOOK_BASE}/{slug}.md"
    # One H1 for the alert, then the three questions of standard 12 in this order.
    assert page.startswith(f"# {EXPECTED[slug][0]}")
    positions = [page.index(heading) for heading in RUNBOOK_HEADINGS]
    assert positions == sorted(positions)


# 17-12: the eight target alerts share one runbook, a section each. The anchor is the one GitHub
# makes from the heading (lower case, spaces to hyphens): `#holding` would open the page's top.
# target: (section heading, anchor)
TARGET_SECTIONS = {
    "pages": ("## Pages", "pages"),
    "holding": ("## Holding a Seat", "holding-a-seat"),
    "joining": ("## Joining the queue", "joining-the-queue"),
    "paying": ("## Paying", "paying"),
}


@pytest.mark.parametrize("speed", ["fast", "slow"])
@pytest.mark.parametrize("target", TARGET_SECTIONS)
def test_a_target_alert_links_its_section_of_the_slow_requests_runbook(
    target: str, speed: str
) -> None:
    heading, anchor = TARGET_SECTIONS[target]
    page = (RUNBOOKS / "slow-requests.md").read_text()

    assert rule(f"slo-{target}-{speed}")["annotations"]["runbook_url"] == (
        f"{RUNBOOK_BASE}/slow-requests.md#{anchor}"
    )
    assert f"\n{heading}\n" in page
    positions = [page.index(heading) for heading in RUNBOOK_HEADINGS]
    assert positions == sorted(positions)


# Which store each store alert reads: a rule that read the other store's series would still have
# the right level, wait and line. slug: (the selector it must have, how many times, the one it
# must not have).
STORE_SELECTORS = {
    "store-down": ('dependency="kept"', 1, 'dependency="cache"'),
    "cache-store-down": ('dependency="cache"', 1, 'dependency="kept"'),
    "kept-store-full": ('store="kept"', 2, 'store="cache"'),
    "kept-store-filling": ('store="kept"', 2, 'store="cache"'),
}


@pytest.mark.parametrize("slug", STORE_SELECTORS)
def test_a_store_alert_reads_the_series_of_the_store_it_is_named_for(slug: str) -> None:
    must, times, must_not = STORE_SELECTORS[slug]
    [expr] = queries(rule(slug))

    assert expr.count(must) == times
    assert must_not not in expr


def test_no_alert_reads_a_metric_that_does_not_exist_or_is_switched_off() -> None:
    known = app_metrics()
    off = switched_off_receiver_metrics()
    read = {
        token
        for item in rules()
        for expr in queries(item)
        for token in re.findall(
            r"\b((?:concert|http_server|redis|system|container)_[a-z0-9_]+)", expr
        )
    }

    assert read
    assert {token for token in read if token.startswith(("concert_", "http_server_"))} <= known
    assert [token for token in read if any(token.startswith(start) for start in off)] == []
    from_receivers = {t for t in read if not t.startswith(("concert_", "http_server_"))}
    assert from_receivers <= RECEIVER_METRICS, sorted(from_receivers - RECEIVER_METRICS)


@pytest.mark.parametrize("slug", EXPECTED)
def test_the_data_source_comes_from_the_environment_never_a_fixed_uid(slug: str) -> None:
    sources = {
        step["datasourceUid"] for step in rule(slug)["data"] if step["datasourceUid"] != "__expr__"
    }

    # Grafana Cloud's Prometheus has another UID: ticket D sets the variable there.
    assert sources == {"${CONCERT_PROMETHEUS_UID}"}


@pytest.mark.parametrize("slug", EXPECTED)
def test_a_quiet_system_is_ok_not_an_alert_except_where_silence_is_the_symptom(slug: str) -> None:
    # No traffic or no store in the window means no data: that is not the symptom an alert names.
    # The exception: the scheduler reports every queue every 30 s, an empty one as 0, so no data
    # means the scheduler stopped, and the late-work alert fires on it (low-level 7).
    # Payments stuck too: its readings come from the scheduler, which also runs reconciliation,
    # so silence means nothing repairs a payment (09-09).
    expected = "Alerting" if slug in {"background-work-late", "payments-stuck"} else "OK"
    assert rule(slug)["noDataState"] == expected


def test_background_work_late_leaves_the_critical_queue_out_and_reads_the_finders() -> None:
    queue_query, finder_query = queries(rule("background-work-late"))

    assert 'queue!="critical"' in queue_query
    assert "concert_jobs_queue_oldest_age_seconds" in queue_query
    # Three of a finder's own intervals past its last run; -1 (never late) while no finder exists.
    assert (
        "3 * max by (finder) (last_over_time(concert_jobs_finder_every_seconds[7d]))"
        in finder_query
    )
    assert "or vector(-1)" in finder_query


def test_defences_busy_also_reads_the_webhook_signature_refusals_per_minute_over_five_minutes() -> (
    None
):
    assert "sum(rate(concert_webhook_refused_total[5m])) * 60 or vector(0)" in queries(
        rule("defences-busy")
    )


def test_defences_busy_counts_every_webhook_provider_together() -> None:
    # Razorpay's refusals (09-05) fire it as Clerk's do: no `provider` filter on the counter.
    [webhook_query] = [q for q in queries(rule("defences-busy")) if "webhook" in q]
    assert "provider" not in webhook_query
    assert "Razorpay" in rule("defences-busy")["annotations"]["description"]


def test_the_stack_gets_the_data_source_variable_and_the_rules_file_read_only() -> None:
    lgtm = service("lgtm")

    assert lgtm["environment"] == {"CONCERT_PROMETHEUS_UID": "prometheus"}
    assert f"./observability/grafana/alerting/concert.yaml:{MOUNTED_ALERTS}:ro" in lgtm["volumes"]


def test_the_rules_are_checked_every_minute_the_metrics_arrive() -> None:
    groups = yaml.safe_load(ALERTS.read_text())["groups"]

    # The metrics are sent every 60 s (07-03): a faster check would read the same point twice. The
    # slow-burn warnings read 6 hours and 3 days, so every 5 minutes is enough (17-12).
    assert {group["name"]: group["interval"] for group in groups} == {
        "concert": "1m",
        "targets": "1m",
        "targets-slow": "5m",
    }


def test_payments_stuck_reads_the_critical_queue_and_the_critical_workers() -> None:
    queue_query, workers_query = queries(rule("payments-stuck"))

    assert queue_query == (
        'max(last_over_time(concert_jobs_queue_oldest_age_seconds{queue="critical"}[2m]))'
    )
    assert workers_query == (
        'max(last_over_time(concert_jobs_workers_answering{group="critical"}[2m]))'
    )


def test_payments_paused_reads_the_razorpay_breaker_of_any_process() -> None:
    [query] = queries(rule("payments-paused"))

    # Each process reports the shared state; the highest is the one to page on.
    assert query == 'max(last_over_time(concert_breaker_state{client="razorpay"}[2m]))'


def test_emails_piling_up_reads_30_minutes_of_unsent_rows_and_the_cap_from_its_gauge() -> None:
    """The lowest unsent reading of 30 minutes over 50 means more than 50 the whole time. The
    series are joined first (`max`, then the subquery): each scheduler start makes a new series,
    and a low taken per series would see only the minutes since a restart (10-06 review). The
    cap comes from the app's setting, never a 300 written into the rule."""
    unsent, sent_today, cap = queries(rule("emails-piling-up"))

    assert unsent == 'min_over_time(max(concert_emails_outbox{count="unsent"})[30m:1m])'
    assert sent_today == 'max(last_over_time(concert_emails_outbox{count="sent_today"}[2m]))'
    assert cap == "max(last_over_time(concert_emails_daily_cap[2m]))"


def test_defences_busy_fires_when_the_captcha_was_skipped_in_every_minute_of_ten() -> None:
    """Low-level 7: "CAPTCHA skipped for 10 minutes". The skips of every process are added up
    per minute first (10-06: a restart starts a new series), then the lowest of the ten is read."""
    assert (
        # [2m]: the app sends every 60 s, so [1m] holds one sample and gives nothing (12-10 run).
        'min_over_time((sum(increase(concert_degraded_total{path="captcha_skipped"}[2m])) '
        "or vector(0))[10m:1m])"
    ) in queries(rule("defences-busy"))
    assert "CAPTCHA" in rule("defences-busy")["annotations"]["description"]


def test_refunds_need_the_admin_reads_both_kinds_of_the_list_from_the_schedulers_gauge() -> None:
    """Both kinds are labels of one gauge, read by the scheduler; the largest of them, joined
    across scheduler restarts (a new series each start), from the last 2 minutes (the scheduler
    sends every 30 s)."""
    [count] = queries(rule("refunds-need-the-admin"))

    assert count == "max(last_over_time(concert_refunds_need_admin[2m]))"


def test_money_and_tickets_disagree_reads_the_latest_run_and_when_it_was() -> None:
    broken, age = queries(rule("money-and-tickets-disagree"))

    # Each worker child that once ran the check keeps sending its own old count: only the child
    # that ran it last is read, or a fixed row would keep the alert on.
    assert "and on (instance) topk(1," in broken
    # As far back as the missed-run side looks: a failed run must not clear a broken row.
    assert "last_over_time(concert_integrity_broken[7d])" in broken
    assert "[26h]" not in broken
    assert 'concert_jobs_finder_last_run_seconds{finder="money-check"}' in broken
    # Two days without a run (3.12): seconds since the newest run, 0 where none ever ran.
    assert age.startswith("(time() - max(last_over_time(")
    assert 'concert_jobs_finder_last_run_seconds{finder="money-check"}[7d]' in age
    assert broken.endswith("or vector(0)")
    assert age.endswith("or vector(0)")


# Low-level 7, Targets: each target's routes, its limit (a bucket edge) and its share over 30 days.
# The allowance is 1 - share: 0.001 for 99.9%, 0.01 for 99%. Literals worked out by hand from the
# table: the page burns at 14.4 times it over 1 h and 5 min (0.0144, 0.144) or 6 times over 6 h and
# 30 min (0.006, 0.06); the warning at 1 times over 3 d and 6 h; the floor is 10 / allowance
# requests (10,000 and 1,000).
# slug: (method and route matchers, limit, page lines, warning line, floor)
TARGETS = {
    "pages": (
        'http_request_method="GET",http_route=~"/api/v1/shows|/api/v1/shows/\\\\{showId\\\\}'
        "|/api/v1/shows/\\\\{showId\\\\}/seat-map|/api/v1/shows/\\\\{showId\\\\}/reservation"
        '|/api/v1/payments/\\\\{paymentId\\\\}"',
        "0.25",
        ("0.0144", "0.006"),
        "0.001",
        "10000",
    ),
    "holding": (
        'http_request_method=~"PUT|DELETE",http_route="/api/v1/shows/{showId}/reservation"',
        "0.5",
        ("0.0144", "0.006"),
        "0.001",
        "10000",
    ),
    "joining": (
        'http_request_method="POST",http_route="/api/v1/shows/{showId}/queue-entries"',
        "1",
        ("0.144", "0.06"),
        "0.01",
        "1000",
    ),
    "paying": (
        'http_request_method=~"POST|PUT",'
        'http_route=~"/api/v1/payments|/api/v1/payments/\\\\{paymentId\\\\}/checkout-result"',
        "1",
        ("0.144", "0.06"),
        "0.01",
        "1000",
    ),
}
ROUTES = re.compile(r'http_request_method=~?"[^"]*",http_route=~?"(?:[^"\\]|\\.)*"')


@pytest.mark.parametrize("target", TARGETS)
def test_a_target_page_burns_at_14_4_or_6_times_over_its_two_window_pairs(target: str) -> None:
    routes, limit, (fast, slow), _, floor = TARGETS[target]
    [expr] = queries(rule(f"slo-{target}-fast"))

    assert set(ROUTES.findall(expr)) == {routes}
    assert set(re.findall(r'le="([^"]+)"', expr)) == {limit}
    assert re.findall(r"\) > ([0-9.]+)", expr) == [fast, fast, slow, slow]
    assert re.findall(r"_count\{[^\[]*\[(\w+)\]\)\) \* 3600", expr) == ["1h", "5m", "6h", "30m"]
    assert set(re.findall(r">= (\d+)", expr)) == {floor}
    assert expr.endswith(" or vector(0)")


@pytest.mark.parametrize("target", TARGETS)
def test_a_target_warning_burns_at_its_pace_over_3_days_and_6_hours(target: str) -> None:
    routes, limit, _, line, floor = TARGETS[target]
    [expr] = queries(rule(f"slo-{target}-slow"))

    assert set(ROUTES.findall(expr)) == {routes}
    assert set(re.findall(r'le="([^"]+)"', expr)) == {limit}
    assert re.findall(r"\) > ([0-9.]+)", expr) == [line, line]
    # The floor is a count in each window, not a rate (17-12: a rate over 3 days never fired).
    assert re.findall(r"sum\(increase\([^\[]*\[(\w+)\]\)\) >= (\d+)", expr) == [
        ("3d", floor),
        ("6h", floor),
    ]
    assert expr.endswith(" or vector(0)")
