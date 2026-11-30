"""Each container's memory over a run, from sample.sh's file: the median of each quarter of the run, and the highest.

Usage: python3 loadtest/memory.py <samples.jsonl>
"""

import json
import re
import sys
from datetime import datetime
from statistics import median

# Growth is named when every quarter is above the one before and the last is this far above the first: a choice for
# reading the table, not a limit. The numbers are printed either way.
GROWTH = 1.05
QUARTERS = 4
UNITS = {"B": 1 / 1024**2, "KiB": 1 / 1024, "MiB": 1, "GiB": 1024}


def main(path: str) -> None:
    readings: dict[str, list[tuple[float, float]]] = {}
    host: list[int] = []
    k6: list[int] = []
    with open(path) as lines:
        for line in lines:
            sample = json.loads(line)
            if sample["kind"] == "host":
                host.append(sample["memory_used"])
                k6.append(sample["k6_cpus_busy"])
            if sample["kind"] != "container":
                continue
            number, unit = re.fullmatch(r"([\d.]+)(\w+)", sample["memory"]).groups()
            at = datetime.fromisoformat(sample["at"]).timestamp()
            readings.setdefault(sample["name"], []).append((at, float(number) * UNITS[unit]))

    start = min(at for series in readings.values() for at, _ in series)
    length = max(at for series in readings.values() for at, _ in series) - start
    print(f"{length / 3600:.2f} h sampled. Memory in MiB: median of each quarter, then the highest.")
    print(f"{'container':36}{'1st':>8}{'2nd':>8}{'3rd':>8}{'4th':>8}{'max':>8}  growth")
    for name, series in sorted(readings.items()):
        parts: list[list[float]] = [[] for _ in range(QUARTERS)]
        for at, used in series:
            parts[min(QUARTERS - 1, int((at - start) * QUARTERS / length))].append(used)
        middle = [median(part) if part else float("nan") for part in parts]
        rising = all(a < b for a, b in zip(middle, middle[1:])) and middle[-1] > GROWTH * middle[0]
        highest = max(used for _, used in series)
        cells = "".join(f"{value:8.0f}" for value in [*middle, highest])
        print(f"{name:36}{cells}  {'rising' if rising else ''}")
    print(f"host memory used: highest {max(host)}%; k6's CPUs busy: highest {max(k6)}%")


if __name__ == "__main__":
    main(sys.argv[1])
