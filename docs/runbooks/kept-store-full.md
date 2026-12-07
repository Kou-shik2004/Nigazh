# Kept store full

Critical. The kept store has held more than 95% of its `maxmemory` (256 MB) for 5 minutes
(`redis_memory_used_bytes` against `redis_maxmemory_bytes`, `store="kept"`).

Commands below use `dc` and `kept` from [production-data.md](production-data.md).

## What Buyers notice

Nothing yet. At 100% the store refuses writes, because it never evicts (policy `noeviction`), and booking pauses with
503 `BOOKING_PAUSED`. Its health check still answers, so [Store down](store-down.md) does not fire. The panel
"Refused writes, last 5 minutes" in "Server and stores" counts those refusals.

## Check first

1. "Server and stores", "Store memory against maxmemory": how fast it grew, and whether it is still growing.
2. What fills it: `kept info keyspace` for the number of keys, then `kept --scan --pattern 'reservations:lock:*' | head`
   (one key per held Seat), `'reservations:account:*'` (one per Buyer's Reservation) and `'ratelimit:*'`. Each of
   these ends by itself: `kept ttl <key>` shows its time to live, and `-1` (none) is a bug. A Show's own keys
   (`reservations:show:<id>:...`) are a few per Show, not one per hold, so they rarely explain growth. A queued Show's waiting line is one key,
   `queue:show:<id>:waiting`, which grows with the Buyers in it. `kept memory usage <key>` shows a key's size.
3. A flood of new keys usually means a flood of requests: look at [Defences busy](defences-busy.md).

## Recover

- Keys that should have ended (no time to live): find the code path that wrote them and fix it. Delete only keys you
  have identified, with `kept del <key>`.
- A real peak (a big sale): a restart empties the store (`dc restart kept-store`) and loses every hold, so restart only
  when booking is already paused. Then raise `--maxmemory` for `kept-store` in `docker-compose.production.yml` if the
  peak was real and the host has the memory ([server-full.md](server-full.md)), and record why.

The alert clears a few minutes after "Store memory against maxmemory" falls under 95%.
