"""What one failure run saw: for each probe, its answers before, during and after the fault, the slowest, and how
long after the undo it answered as before again. Then the queue's places and the app's log lines by phase.

Usage: loadtest/failure-report.py <run folder>
"""

import collections
import json
import pathlib
import re
import sys

folder = pathlib.Path(sys.argv[1])


def lines(name: str) -> list[dict]:
    path = folder / name
    found = []
    if path.exists():
        for line in path.read_text().splitlines():
            try:
                found.append(json.loads(line))
            except ValueError:
                pass
    return found


times = {line["event"]: line["t"] for line in lines("fault.jsonl")}
inject, undone = times["inject"], times["undone"]


def phase(t: float) -> str:
    return "before" if t < inject else "during" if t < times["undo"] else "after"


def answer(line: dict) -> str:
    code = f" {line['code']}" if line.get("code") else ""
    retry = f" retry={line['retry_after']}" if line.get("retry_after") else ""
    down = f" {line['health']} {line['down']}" if line.get("down") else ""
    return f"{line['status']}{code}{retry}{down}"


probes = collections.defaultdict(list)
for line in lines("probe.jsonl"):
    probes[line["probe"]].append(line)

print(f"fault held {times['undo'] - times['injected']:.0f} s")
for name, answers in sorted(probes.items()):
    answers.sort(key=lambda line: line["t"])
    print(f"\n== {name}")
    normal = {answer(a) for a in answers if phase(a["t"]) == "before"}
    for part in ("before", "during", "after"):
        held = [a for a in answers if phase(a["t"]) == part]
        if not held:
            print(f"  {part:6} no request")
            continue
        counts = collections.Counter(answer(a) for a in held)
        slowest = max(a["seconds"] for a in held)
        seen = "; ".join(f"{n}x {what}" for what, n in counts.most_common())
        print(f"  {part:6} slowest {slowest:6.2f} s  {seen}")
    late = [a for a in answers if a["t"] >= undone and answer(a) not in normal]
    if late:
        print(
            f"  last answer unlike before: {late[-1]['t'] - undone:.0f} s after the undo ({answer(late[-1])})"
        )

print("\n== queue places (member and score)")
places = {}
for name in ("before", "after", "later"):
    path = folder / f"queue-{name}.txt"
    text = path.read_text().split() if path.exists() else []
    places[name] = dict(zip(text[::2], text[1::2], strict=False))
    print(f"  {name}: {len(places[name])} waiting")
for name in ("after", "later"):
    both = places["before"].keys() & places[name].keys()
    same = sum(places["before"][m] == places[name][m] for m in both)
    print(f"  of {len(both)} in before and {name}: {same} kept their place")

print("\n== app log lines (warnings, errors, let-ins) by phase")
counts: dict[str, collections.Counter] = collections.defaultdict(collections.Counter)
for line in (folder / "logs.jsonl").read_text().splitlines():
    try:
        entry = json.loads(line)
        stamp = entry["timestamp"]
        t = __import__("datetime").datetime.fromisoformat(stamp).timestamp()
        what = f"{entry.get('level')} {entry.get('event')}"
        counts[what][phase(t)] += 1
    except (ValueError, KeyError):
        found = re.match(r"[A-Za-z_.]*(Error|Traceback)[^:]*", line)
        counts[f"text {found.group(0) if found else line[:60]}"]["no time"] += 1
for what, seen in sorted(counts.items(), key=lambda item: -sum(item[1].values()))[:25]:
    print(f"  {sum(seen.values()):6}  {what}  {dict(seen)}")

for name in ("verify.txt", "restarts.txt", "autoheal.txt"):
    path = folder / name
    if path.exists():
        print(f"\n== {name}\n{path.read_text().strip()[-1500:]}")
k6 = folder / "k6.txt"
if k6.exists():
    wanted = re.compile(
        r"dropped_iterations|http_req_failed|server_errors|not_paid|paid\.\.|queue_events|streams_"
    )
    print("\n== k6")
    print(
        "\n".join(
            line
            for line in k6.read_text().splitlines()
            if wanted.search(line) and "level=" not in line
        )
    )
