# The Razorpay breaker is pybreaker with our own storage, `calling()` and a trial gate

3.7 says: after several failures calls fail at once, then one call tests Razorpay; the state is kept in Redis so every app copy
and worker shares it, and with Redis down each process falls back to its own memory. pybreaker 1.4.1 is the library 3.7 names,
and used as its README shows it, it does none of the last three things. Read from its source and tried in scratch runs
(24 Nov 2026, the real kept store):

| Claim in 3.7 | What pybreaker does | Scratch run |
|---|---|---|
| Calls in one process do not hold each other up | `call()` holds one lock for the whole guarded call (issue #55, open; two pull requests to remove the lock were closed unmerged) | 10 threads, a 1 s call each: `call()` 10.0 s, `calling()` 1.0 s |
| With Redis down each process keeps its own count | `CircuitRedisStorage` answers "closed" and 0 failures on any Redis error, and drops every write: the breaker never opens | Redis unreachable, 10 failing calls: all 10 reach the service, state `closed`, counter 0 |
| The breaker can be built with Redis down | The constructor runs `SETNX` with no guard and raises `ConnectionError` | Built against a dead port: raised |
| One call tests the service | In half-open every thread and every process runs its own test call (issues #44 and #113) | 10 threads in half-open through `calling()`: all 10 ran |

## Decision

Keep pybreaker (the state machine, the listener events, the `exclude` rule), through its documented extension points:

- **`breaker.calling()`, never `breaker.call()`**: the lock is not held while Razorpay answers.
- **`SharedStorage`**, a `CircuitBreakerStorage` that writes to the kept store and to a copy in memory. It reads the store, unless a
  command to it failed since a write last worked; then it reads the copy. A full store (`noeviction`: reads answer, writes are
  refused) is treated like a lost connection, because a breaker that cannot write never opens.
- **`TrialGate`**, redis-py's `Lock` in the kept store (`SET key token NX PX`; a lock in the process when the store is down). A
  half-open call that does not get it is refused at once as `PaymentsPausedError`. The taker's change of state releases it, and only
  the taker can: the release deletes the key only while it holds the taker's token. Its expiry only covers a taker that died.
  (6 Dec, v1-1 12: the first gate was a plain `SET NX` and `DEL` on any change of state. pybreaker also tells a process of a change it
  only noticed, so a process that noticed `open` late deleted another process's gate, and a second test call went out.)
- `throw_new_error_on_trip=False`, so the call that makes the last failure raises its own error and not pybreaker's.
- Only `RazorpayUnavailable` and `RazorpayAnswerInvalid` count as failures. A 4xx refusal is our request, not Razorpay's health.

## Options not taken

- **`purgatory`, `circuitbreaker`, `aiobreaker`** (PyPI and repositories read, 24 Nov): purgatory (3.0.2, MIT, 5 stars) is little used;
  `circuitbreaker` has no shared state; aiobreaker's last release is 2021. None of them shares state through Redis out of the box.
- **pybreaker's own `CircuitRedisStorage`**: see the table.
- **A breaker written by hand**: more code than the 120 lines of storage and gate, and no state machine tested by others.

## Cost

- **Every storage command is a Redis command**: about two per call (one read, one write). With a hung kept store each costs the store's
  1 s timeout; booking is paused then anyway (the Reservation read needs the store).
- **After the store comes back a process reads the store's count**, not its own: failures it counted alone are forgotten.
- **A change of state is counted once for each process that sees it** (`concert.breaker.changes`), so read it as a rate of change,
  not as a number of openings.
- **A bug of ours in the guarded block is treated as "not Razorpay's fault"** and so counts as a success; the guarded block is only the SDK
  call and the parsing of its answer.
- Pinned to pybreaker's 1.4.x listener and storage interfaces. If its issues #55 and #113 are fixed, the `calling()` and gate parts can go.
