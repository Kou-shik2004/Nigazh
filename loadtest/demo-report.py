"""One demo run in numbers (V1.1 ticket 10): what demo-size.sh compares between sizes, and the results page's numbers.

Reads the run folder: `size` (API copies, space inside), k6's `summary.json`, `queue.jsonl` (the let-ins), the
sampler's `samples.jsonl` (CPU and memory) and `emails.txt`. Prints a few lines, then one JSON line (`report:`).
Usage: python3 loadtest/demo-report.py <run folder>
"""

import json
import re
import statistics
import sys
from datetime import datetime
from pathlib import Path


def metric(summary: dict, name: str, stat: str) -> float | None:
    found = summary["metrics"].get(name)
    return None if found is None else found.get(stat)


def seconds(text: str) -> float:
    return datetime.fromisoformat(text.replace("Z", "+00:00")).timestamp()


def main(folder: Path) -> None:
    copies, inside = (int(n) for n in (folder / "size").read_text().split())
    summary = json.loads((folder / "summary.json").read_text())

    # The first let-in of each account, from the app's own lines.
    admitted: dict[str, float] = {}
    for line in (folder / "queue.jsonl").read_text().splitlines():
        try:
            event = json.loads(line)
        except ValueError:
            continue
        if event.get("event") == "queue_admitted":
            at = seconds(event["timestamp"])
            admitted[event["account_id"]] = min(at, admitted.get(event["account_id"], at))
    times = sorted(admitted.values())
    span = times[-1] - times[0] if len(times) > 1 else 0
    per_10s: dict[int, int] = {}
    for at in times:
        per_10s[int(at // 10)] = per_10s.get(int(at // 10), 0) + 1

    # CPU in % of one core and memory in MiB, per container name without its number, and the host's own lines.
    cpu: dict[str, list[float]] = {}
    memory: dict[str, list[float]] = {}
    k6_busy: list[int] = []
    host_memory: list[int] = []
    for line in (folder / "samples.jsonl").read_text().splitlines():
        sample = json.loads(line)
        if sample["kind"] == "container":
            name = re.sub(r"^concert-staging-|-\d+$", "", sample["name"])
            cpu.setdefault(name, []).append(float(sample["cpu"].rstrip("%")))
            used = re.match(r"([\d.]+)(GiB|MiB|KiB|B)", sample["memory"])
            if used:
                factor = {"GiB": 1024, "MiB": 1, "KiB": 1 / 1024, "B": 1 / 1048576}[used[2]]
                memory.setdefault(name, []).append(float(used[1]) * factor)
        elif sample["kind"] == "host":
            k6_busy.append(sample["k6_cpus_busy"])
            host_memory.append(sample["memory_used"])

    def busy(name: str) -> tuple[float, float]:
        values = cpu.get(name) or [0.0]
        return round(statistics.median(values)), round(max(values))

    emails = (folder / "emails.txt").read_text().split()
    report = {
        "copies": copies,
        "inside": inside,
        "admitted": len(admitted),
        "let_in_per_s": round(len(admitted) / span, 1) if span else None,
        "let_in_peak_10s": max(per_10s.values(), default=0) / 10,
        "join_p99_ms": metric(summary, "http_req_duration{route:join,when:countdown}", "p(99)"),
        "join_open_p99_ms": metric(summary, "http_req_duration{route:join,when:open}", "p(99)"),
        "seat_map_p999_ms": metric(summary, "http_req_duration{route:seat-map}", "p(99.9)"),
        "reserve_p999_ms": metric(summary, "http_req_duration{route:reserve}", "p(99.9)"),
        "start_payment_p99_ms": metric(summary, "http_req_duration{route:start-payment}", "p(99)"),
        "map_delay_p95_ms": metric(summary, "map_delay", "p(95)"),
        "time_to_paid_p95_ms": metric(summary, "time_to_paid", "p(95)"),
        "failed_rate": metric(summary, "http_req_failed", "value"),
        "server_errors": metric(summary, "server_errors", "count") or 0,
        "paid": metric(summary, "paid", "count") or 0,
        "sold_out": metric(summary, "sold_out", "count") or 0,
        "join_busy": metric(summary, "join_busy", "count") or 0,
        "never_admitted": metric(summary, "never_admitted", "count") or 0,
        "api_cpu_median_max": busy("api"),
        "postgres_cpu_median_max": busy("postgres"),
        "kept_store_cpu_median_max": busy("kept-store"),
        "cache_store_cpu_median_max": busy("cache-store"),
        "edge_cpu_median_max": busy("edge"),
        "critical_worker_cpu_median_max": busy("worker-critical"),
        "k6_cpus_busy_max": max(k6_busy, default=0),
        "host_memory_max": max(host_memory, default=0),
        "critical_worker_memory_max_mib": round(max(memory.get("worker-critical") or [0])),
        "emails": {
            "tickets": int(emails[0]),
            "sent": int(emails[1]),
            "p50_s": emails[2] if len(emails) > 2 else None,
            "p95_s": emails[3] if len(emails) > 3 else None,
            "max_s": emails[4] if len(emails) > 4 else None,
        },
    }
    for key, value in report.items():
        print(f"{key}: {value}")
    print("report: " + json.dumps(report))


if __name__ == "__main__":
    main(Path(sys.argv[1]))
