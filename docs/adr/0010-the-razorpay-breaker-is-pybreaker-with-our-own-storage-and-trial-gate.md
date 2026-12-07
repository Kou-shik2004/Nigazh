# The Razorpay breaker is pybreaker with our own storage, `calling()` and a trial gate

Status: accepted on 24 Nov 2026; the trial gate changed on 6 Dec 2026.

## Context

When Razorpay fails several times, calls to it should fail at once, and then one call should test it again. Every app
copy and worker should share that state through the kept store (a Redis-compatible store), and with the store down
each process should fall back to its own memory. pybreaker 1.4.1, used as its README shows, does none of the last
three. Read from its source and tried in scratch runs (24 Nov 2026):

| Need | What pybreaker does | Scratch run |
|---|---|---|
| Calls in one process do not hold each other up | `call()` holds one lock for the whole guarded call (issue #55, open) | 10 threads, 1 s each: `call()` 10.0 s, `calling()` 1.0 s |
| With the store down, each process keeps its own count | `CircuitRedisStorage` answers "closed" and 0 failures on any Redis error, and drops every write | Store unreachable, 10 failing calls: all 10 reach Razorpay, the breaker stays closed |
| The breaker can be built with the store down | The constructor runs `SETNX` with no guard | Built against a dead port: raised `ConnectionError` |
| One call tests the service | In half-open, every thread and process runs its own test call (issues #44 and #113) | 10 threads in half-open: all 10 ran |

## Decision

Keep pybreaker for its state machine, listener events and `exclude` rule, and use its documented extension points
([`backend/src/payments/breaker.py`](../../backend/src/payments/breaker.py)):

- `breaker.calling()`, never `breaker.call()`, so the lock is not held while Razorpay answers.
- `SharedStorage` writes to the kept store and to a copy in memory. It reads the store, unless a command to it failed
  since a write last worked; then it reads the copy. A full store is treated like a lost one, because a breaker that
  cannot write never opens.
- `TrialGate` is redis-py's `Lock` in the kept store (a lock in the process when the store is down). A half-open call
  that does not get it is refused at once. Only the taker can release it. The first gate was a plain `SET NX` and
  `DEL`; a process that noticed `open` late deleted another's gate, and a second test call went out, so it was
  replaced.
- Only `RazorpayUnavailable` and `RazorpayAnswerInvalid` count as failures. A 4xx refusal is about our request, not
  Razorpay's health.

## Options considered

- purgatory, circuitbreaker, aiobreaker: purgatory is little used, circuitbreaker has no shared state, and
  aiobreaker's last release is from 2021. None shares state through Redis out of the box.
- pybreaker's own `CircuitRedisStorage`: see the table.
- A breaker written by hand: more code than the storage and the gate, and no state machine tested by others.

## Consequences

- Each guarded call costs about two store commands. With a hung store each costs the store's 1 s timeout, but booking
  is paused then anyway.
- After the store comes back, a process reads the store's count; failures it counted alone are forgotten.
- A change of state is counted once by each process that sees it, so the metric `concert.breaker.changes` is a rate,
  not a number of openings.
- The code is tied to pybreaker's 1.4.x listener and storage interfaces. If issues #55 and #113 are fixed, the
  `calling()` and gate parts can go.
