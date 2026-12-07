# Kept store filling

Warning. The kept store has held more than 80% of its `maxmemory` (256 MB) for 10 minutes. It never evicts, so it only
empties as keys end. This is the early warning; [Kept store full](kept-store-full.md) at 95% is the critical one, and
at 100% booking pauses.

## What Buyers notice

Nothing.

## Check first

1. "Server and stores", "Store memory against maxmemory": a steady climb, or a peak that is already falling? A sale
   fills the store, then its holds end.
2. Overview, "Requests per second": more Buyers means more holds, which is normal. The same traffic with a rising line
   means keys are not ending.
3. What holds the memory: step 2 of [Kept store full](kept-store-full.md#check-first).

## Recover

- A peak that falls back needs nothing; note the size it reached.
- A steady climb: find the keys that do not end and fix the code, as in [Kept store full](kept-store-full.md#recover).
- If it will reach 95% before a fix is out, plan a restart for a quiet moment (it empties the store and every hold with
  it).
