# Backend notes: what broke, and how the tools really behave

One entry per problem met while building, newest last: the symptom, the cause, the fix. Written so a stranger can use it.
Decisions with a trade-off are in `docs/adr/`.

## The in-memory store (Redis and Valkey scripts)

**A script with a `#!lua` first line does not write less than one without it.** The Redis docs say a script that starts
with `#!lua` is refused as a whole when the store is full, while a script without that line fails at its first write, so
an earlier write could already be done. On Redis 8, with `noeviction`, both variants wrote nothing when the store was full
from the start, and both ran to the end when the limit was crossed halfway through a script of twelve `SET` commands. Both
raise redis-py's `OutOfMemoryError` (a `ResponseError` subclass, so it must be listed before a general `ResponseError`
catch). The first line only gives an earlier refusal. Do not rely on it for "all or none": make a script read everything
first and write after, as the reserve script does.

**Seat indexes are per Show, so a query that forgets the Show finds one Seat in every Show.** With one Show in the test
database every index finds exactly one row, and the missing `WHERE show_id = ...` passes every test. Test any read or write
that belongs to a parent with two parents that share the same child values.

**A scan or a script on a shared test store must not change `maxmemory` while other tests run.** The setting is
server-wide, so it breaks every test using the same server at that moment. Simulate a full store with a client that raises
`OutOfMemoryError`, and try the real server once by hand on an idle stack, restoring the limit in a `finally`.

**Picking seats inside the reserve script costs about 6 ms on the largest Block, and blocks the store for that time.** A
Block has at most 26 rows of 200 Seats. With every other Seat locked, so that no run exists and all 26 rows are scanned
(one `MGET` per row), the script took a median of 5.9 ms on Redis 8.10.3 (p95 6.9 ms, max 12.5 ms); an empty Block finds
its run in 0.4 ms. Redis runs one script at a time, so a request like this holds every other store command for that long.
At the reserve route's global cap (100 a second) the worst case is 0.6 s of store time a second. The load test (17)
measures it; if it matters, skip rows by a free-Seat count.

**Worked examples of a rule are computed by running the rule, not by hand once.** The plan for best available said a 5-Seat
row asked for 2 gives Seats 2-3 and for 3 gives 2-4; the real answers are 1-2 (the pairs 1-2 and 2-3 tie for the centre,
the left wins) and 1-3. Run the rule on a scratch store and copy the results into the tests as literals.

## Request models

**A union of two request models puts the member's tag into every error location.** `Annotated[A, Tag("a")] | Annotated[B,
Tag("b")]` with a callable `Discriminator` reports a bad `seats.0` as `("seats", "seats", 0)` (Pydantic 2.14), so the API's
field name would read `seats.seats.0` and every client's error handling would change. For a request with two forms (Seat
indexes, or a Block and a count) use one model with optional fields and a `model_validator(mode="after")` that checks "one
form, whole". An optional list that must not be `null` or empty when sent is `Field(default_factory=list, min_length=1)`:
the default is not validated, so only a sent value meets the constraint.
