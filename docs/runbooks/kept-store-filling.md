# Kept store filling

Warning. The kept store holds more than 80% of its `maxmemory` (256 MB) for 10 minutes. It never evicts, so it can only fill until something ends keys or it is emptied.

## What Buyers notice

Nothing. This is the early line: "Kept store full" (95%) is the one that pages, and 100% pauses booking.

## Check first

1. "Server and stores", "Store memory against maxmemory": growing steadily, or a peak that is already falling? A sale in progress fills it and then ends its holds.
2. What holds the memory: `docker compose exec kept-store redis-cli info keyspace` and a scan of `reservations:*` and `ratelimit:*` keys (see "Kept store full", step 2).
3. Compare with the Overview's request rate: more Buyers means more holds, which is normal; the same traffic with a rising line means keys are not ending.

## Recover

- A peak that falls back needs nothing; note the size it reached.
- A steady climb: find the keys that do not end (as in "Kept store full") and fix the code. Raise `maxmemory` only if the load is real and the host has the memory.
- If it will reach 95% before you can fix it, plan the restart for a quiet moment (it empties the store and every hold with it).
