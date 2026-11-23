# Kept store full

Critical. The kept store holds more than 95% of its `maxmemory` (256 MB) for 5 minutes (`redis_memory_used_bytes` against `redis_maxmemory_bytes`).

## What Buyers notice

Nothing yet, until the store reaches 100%. Then it **refuses writes** (it never evicts: policy `noeviction`) and booking pauses with 503 `BOOKING_PAUSED`, while its health check
still answers, so "Store down" does not fire. The panel "Refused writes" in "Server and stores" counts those refusals.

## Check first

1. "Server and stores", "Store memory against maxmemory": how fast it grew, and whether it is still growing.
2. What fills it. In the store: `docker compose exec kept-store redis-cli --scan --pattern 'reservations:*' | head` and `... --pattern 'ratelimit:*'`. Reservation holds end by themselves
   in minutes (each key has a time to live); a key without one is a bug.
3. `docker compose exec kept-store redis-cli info memory` and `info keyspace`: the number of keys and the biggest consumers (`MEMORY USAGE <key>`).
4. A flood of new keys is usually a flood of requests: look at "Defences busy" and the rate-limit panel.

## Recover

- **Keys that should have ended** (no time to live): find the code path that wrote them and fix it. Delete only keys you have identified (`redis-cli DEL <key>`); never `FLUSHALL` while
  Buyers hold Seats, because every hold is lost.
- **A real peak** (a big sale): restarting the store empties it (`docker compose restart kept-store`), at the cost of every hold, so do it only when booking is already paused.
  Then raise `maxmemory` in `docker-compose.yml` if the peak was real and the host has memory (see "Server full"), and record why.
- Watch "Store memory against maxmemory" fall under 95%; the alert resolves after a few evaluations.
