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
