"""The queue's order after a rush run, read from what was stored (3.8; standard 14: the HTTP answers are not the
truth). Reads the run folder: `waiting.txt` (the stored queue every 2 s), `queue.jsonl` (the app's join and let-in
lines), `opens_at` and `bots.txt`. Exits 1 when a rule is broken.

Usage: python3 loadtest/order.py <run folder>
"""

import json
import math
import sys
from datetime import datetime
from pathlib import Path

# A join is decided by the app's clock just before its line is written: ones this close to the opening may be either.
EDGE_SECONDS = 0.5
# Two app copies let in at once, and their lines are not written in the store's order.
SAME_BATCH_SECONDS = 1.5


def seconds(stamp: str) -> float:
    return datetime.fromisoformat(stamp).timestamp()


def ranks(values: list[float]) -> list[float]:
    order = sorted(range(len(values)), key=values.__getitem__)
    out = [0.0] * len(values)
    for rank, index in enumerate(order):
        out[index] = float(rank)
    return out


def correlation(a: list[float], b: list[float]) -> float:
    mean = (len(a) - 1) / 2
    top = sum((x - mean) * (y - mean) for x, y in zip(a, b, strict=True))
    return top / sum((x - mean) ** 2 for x in a)


def main(folder: Path) -> int:
    opens = int((folder / "opens_at").read_text()) / 1000
    bots = set((folder / "bots.txt").read_text().split())
    joined: dict[str, float] = {}
    admitted: dict[str, float] = {}
    dropped: set[str] = set()
    for line in (folder / "queue.jsonl").read_text().splitlines():
        try:
            event = json.loads(line)
        except ValueError:
            continue
        account, at = event["account_id"], seconds(event["timestamp"])
        if event["event"] == "queue_joined":
            joined.setdefault(account, at)
        elif event["event"] == "queue_admitted":
            admitted[account] = min(at, admitted.get(account, at))
        else:
            dropped.add(account)

    # Each account's places as stored up to its first let-in: afterwards a Buyer may be sent to the back.
    stored: dict[str, set[float]] = {}
    for line in (folder / "waiting.txt").read_text().splitlines():
        at, account, score = line.split()
        if account not in admitted or int(at) / 1000 < admitted[account]:
            stored.setdefault(account, set()).add(float(score))

    broken: list[str] = []
    moved = [a for a, scores in stored.items() if len(scores) > 1]
    if moved:
        broken.append(f"{len(moved)} accounts' stored place changed while waiting")
    score = {a: min(scores) for a, scores in stored.items()}

    countdown = [a for a in score if a in joined and joined[a] < opens - EDGE_SECONDS]
    late = [a for a in score if a in joined and joined[a] > opens + EDGE_SECONDS]
    wrong_countdown = sum(score[a] >= 1 for a in countdown)
    wrong_late = sum(score[a] < 1 for a in late)
    if wrong_countdown:
        broken.append(f"{wrong_countdown} countdown joiners did not get a raffle place")
    if wrong_late:
        broken.append(f"{wrong_late} later joiners got a raffle place")

    countdown.sort(key=joined.__getitem__)
    rho = correlation(list(map(float, range(len(countdown)))), ranks([score[a] for a in countdown]))
    # A random order's correlation is about 0, with a spread of 1/sqrt(n).
    bound = max(0.05, 3 / math.sqrt(len(countdown)))
    if abs(rho) > bound:
        broken.append(f"countdown places follow the join order (rho {rho:.3f}, bound {bound:.3f})")

    places = ranks([score[a] for a in countdown])
    bot_places = [places[i] / (len(countdown) - 1) for i, a in enumerate(countdown) if a in bots]
    bot_mean = sum(bot_places) / len(bot_places) if bot_places else float("nan")
    # The demo run has no bots (bots.txt empty).
    if bot_places and not 0.35 <= bot_mean <= 0.65:
        broken.append(f"the bots, first to click, average place {bot_mean:.2f} of the line (0 is the front)")

    # Let-ins in place order: nobody is let in after someone behind them, beyond one batch.
    line_up = sorted((at, score[a], a) for a, at in admitted.items() if a in score)
    jumped = 0
    behind = -1.0
    earlier = 0
    for at, place, _ in line_up:
        while earlier < len(line_up) and line_up[earlier][0] < at - SAME_BATCH_SECONDS:
            behind = max(behind, line_up[earlier][1])
            earlier += 1
        jumped += place < behind
    if jumped:
        broken.append(f"{jumped} let-ins came after someone placed behind them")
    # The same rule for those never let in: nobody placed ahead of a let-in Buyer is left waiting.
    last_in = max((place for _, place, _ in line_up), default=-1.0)
    left = [a for a in score if a not in admitted and a not in dropped and score[a] < last_in]
    if left:
        broken.append(f"{len(left)} still waiting although someone behind them was let in")

    print(f"joined {len(joined)}, let in {len(admitted)}, dropped while away {len(dropped)}")
    print(f"countdown {len(countdown)}, later {len(late)}, let in with a stored place {len(line_up)}")
    print(f"join order against place order: rho {rho:.3f} (bound {bound:.3f})")
    print(f"bots {len(bot_places)}, average place {bot_mean:.2f} (0 front, 1 back)")
    if not countdown or not line_up:
        broken.append("nothing to check: no countdown joiner or no let-in with a stored place")
    for problem in broken:
        print(f"BROKEN: {problem}")
    return 1 if broken else 0


if __name__ == "__main__":
    sys.exit(main(Path(sys.argv[1])))
