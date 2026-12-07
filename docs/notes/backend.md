# Backend notes: what broke, and how the tools really behave

Problems met while building the backend, grouped by part: the symptom, the cause and the fix, with the library
version and the date where they matter. Each was tried on the real thing (a scratch run, a test or an app run) before
it was written here. Decisions with a trade-off are in the [ADRs](../adr/README.md); how the system works is in
[DESIGN.md](../../DESIGN.md).

## Contents

- [The stores, the cache and the database](#the-stores-the-cache-and-the-database)
- [Background jobs](#background-jobs)
- [Sign-in (Clerk)](#sign-in-clerk)
- [Payments (Razorpay)](#payments-razorpay)
- [Email, Posters and outside checks](#email-posters-and-outside-checks)
- [The queue](#the-queue)
- [Observability](#observability)
- [Tests, Docker and staging](#tests-docker-and-staging)

## The stores, the cache and the database

### The in-memory store (Redis and Valkey scripts)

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
At the reserve route's global cap (100 a second) the worst case is 0.6 s of store time a second. The load test
measures it; if it matters, skip rows by a free-Seat count.

**On a full store a plain `#!lua` script is refused, even a read-only one; flags decide.** Tried on Redis 8.10.3 with
`noeviction` and a 2 MB `maxmemory` filled until a `SET` failed. A script that only reads (`ZRANGE`, `GET`, `TIME`) ran
without a first line, was refused with `OutOfMemoryError` under `#!lua`, and ran under `#!lua flags=no-writes`. A script
that only removes keys (`DEL`, `ZREM`) was refused under `#!lua` and ran without a first line or under
`#!lua flags=allow-oom`. So the seat map read is `#!lua flags=no-writes` (browsing must work on a full store) and
the release is `#!lua flags=allow-oom` (it gives memory back). Plain commands (`HMGET`, `TIME`) are never refused for
memory. The reserve script keeps a plain `#!lua`: it writes, so booking pauses on a full store. A test cannot show the
flags (the shared test store must not be filled), so they are proved by this run, not by a test.

**A script that writes can still need `allow-oom`, and then it writes on a full store too.** Tried on Redis 8.10.3,
`noeviction`, `maxmemory 1`: the release (deletes keys, then notes the freed Seats in a hash) and the seat map flush
(`INCR`, `PUBLISH`) ran; a plain write and the reserve script were refused with nothing written.

**Pub/sub channels are the whole server's, not one database's.** Two test workers on different database numbers hear
each other's messages, so a test that publishes uses its own random IDs.

**A browser sends no `Origin` on a GET to its own site.** Checked in Chromium with `EventSource`: same origin sends only
`Sec-Fetch-Site: same-origin`; another port sends `Origin` and `same-site`; another host `Origin` and `cross-site`.

**Worked examples of a rule are computed by running the rule, not by hand once.** The plan for best available said a 5-Seat
row asked for 2 gives Seats 2-3 and for 3 gives 2-4; the real answers are 1-2 (the pairs 1-2 and 2-3 tie for the centre,
the left wins) and 1-3. Run the rule on a scratch store and copy the results into the tests as literals.

### The cache (`cashews`)

**`@cache(lock=True)` takes the lock on every read, a hit too.** Tried on `cashews` 7.6.0 against a real store: a hit with
`lock=True` sent 5 commands (`SET NX`, two `GET`, `EVALSHA` to unlock, `DEL`); a hit without it sent one `GET`. The lock
wraps the whole decorator, so readers of one hot key also go one after another, and a reader waiting for the lock retries
with no pause (upstream issue 333, open). The code reads the copy first and takes the library's own `lock()` only on a
miss, with `check_interval=0.01`, then reads again before it fills: 20 concurrent readers of a missing key made one
database read.

**With `pickle_type="json"`, bytes that are not JSON raise from `get`; they are not a miss.** A pickled value raised
`UnicodeDecodeError` and broken JSON raised `JSONDecodeError` (both `ValueError`); `cashews` catches only unpickling errors.
The pickle is never loaded. Valid JSON of another shape comes back as a plain dict, so the caller validates it and treats a
failure as a miss.

**The default `suppress=True` hides a failing store.** A refused connection answers "miss" and the library logs it itself,
so the caller can neither answer in its own way nor count it. With `suppress=False`, `get`, `set` and `lock` raise
`CacheBackendInteractionError`; `init()` still works with the store down (the first command fails).

**The `cashews` client makes one attempt per command and does not retry.** Counted with a local listener that accepts a
connection and then drops it (a lost connection) or never answers (a hung store): one connection for one `get`, with and
without an explicit `Retry(NoBackoff(), 0)`. A hung store costs exactly one command timeout per request (about 1.03 s in the
app run, with the default 1 s), so retries do not stack with the caller's.

**`close()` ends with a `DeprecationWarning`.** `cashews` 7.6.0 calls redis-py's `close()`, which redis-py 8 deprecates for
`aclose()`. It is harmless and shows in test runs; it goes away when `cashews` changes the call.

### Shared memory and parallel queries (29 Nov 2026)

- Docker gives a container 64 MB of `/dev/shm`. Postgres 18 shares a parallel query's memory there, and the money check on
  107,500 Bookings failed with `DiskFull: could not resize shared memory segment`. Compose gives Postgres `shm_size: 256mb`;
  with it the three checks take 0.24 s or less each. A managed database (RDS) sizes this itself.

### Request models

**A union of two request models puts the member's tag into every error location.** `Annotated[A, Tag("a")] | Annotated[B,
Tag("b")]` with a callable `Discriminator` reports a bad `seats.0` as `("seats", "seats", 0)` (Pydantic 2.14), so the API's
field name would read `seats.seats.0` and every client's error handling would change. For a request with two forms (Seat
indexes, or a Block and a count) use one model with optional fields and a `model_validator(mode="after")` that checks "one
form, whole". An optional list that must not be `null` or empty when sent is `Field(default_factory=list, min_length=1)`:
the default is not validated, so only a sent value meets the constraint.

## Background jobs

### The job runner (Celery 5.7.0, Redis broker)

Every line below was tried on the real broker with real worker processes (scratch runs and the tests).

**A soft shutdown always waits its whole window.** `worker_soft_shutdown_timeout` (started by SIGQUIT, or by SIGTERM with
`REMAP_SIGTERM=SIGQUIT`) is a plain `sleep` once a task runs (`wait_for_soft_shutdown`; the same on Celery's `main`): a task of
2 s held the stop for 21 s with a window of 20 s, and an idle worker stopped in 2 s. A plain SIGTERM (warm) finishes the running
task, leaves the tasks that had not started on the queue and exits 0 at once. A task longer than Docker's stop wait is killed (137)
and its message stays unacknowledged. So the workers stop warm, the stop wait (150 s) is above the longest task limit (120 s), and
`JobTask` refuses a limit above 120 s or at the visibility timeout.

**kombu looks for lost tasks only every 100 s.** The sweep runs every `unacked_restore_interval` (10 s) times
`unacked_restore_throttle` (10). A task whose worker was killed ran again after 93 s with a visibility timeout of 15 s. The app
sets the interval to 10 s and the throttle to 1: the same run took 13 s. Recovery is the visibility timeout plus up to 10 s.

**`queue=` on a task is deprecated in Celery 5.7 (no effect from 6.0).** It warns when the task binds. A task's queue is its route
by name (`task_routes`), so the sender needs the name-to-queue map, not the task code.

**`accept_content` is a consumer setting.** The sender sends a pickled or YAML message without complaint; only the worker refuses it
(and discards it). The test publishes one of each and checks the task did not run.

**A control command's channel is shared by every Redis database.** `inspect().ping()` and the workers' answers travel on pub/sub
channels, which are global to the server, not to one database number. Two test workers with the same node name answer each other. The
tests' node names carry the pytest worker's name, and every command names its destination.

**A lambda cannot be a Celery task** (it builds a signature check with `exec` and needs a real function name).

**Sentry: a given `data_collection` turns every key you leave out ON.** With only `user_info`, `cookies` and `http_bodies` named, the
SDK still collected the values of every store command (a Redis breadcrumb read `RPUSH 'key' '{"event": "started"}'`), the queue and the
stack frames' variables. `core/logging.py` names `stack_frame_variables`, `database_query_data` and `queues` as `False`. With them the
Celery event holds the task name, the task ID tag and the key of the command, and no argument. The Celery integration already ignores
`Retry`, `Ignore` and `Reject`, so a task that retries a passing error sends nothing.

**Celery's own line per task carries the return value and the exception's text** (`Task x[id] succeeded in 0.003s: None`, `raised
unexpected: TypeError("... 'wrong'")`). Both can hold personal data, so `celery.app.trace` is switched off and the app writes
`task_succeeded` and `task_failed` itself.

**`Celery.start()` returns an exit code only for a failed start**; a stop on SIGTERM returns normally (exit 0). `worker_main` returns
nothing, so `src/worker.py` calls `start`.

**The scheduler answers `celery inspect ping` only with `beat_enable_remote_control=True`** (new in 5.7.0); its node is
`celerybeat@<machine>`.

**Docker restarts a container only when it exits.** An unhealthy one is only marked (ADR 0009). A `docker pause` fails the health
probe at once, and autoheal restarted a paused worker 3 s later; a hung process (SIGSTOP) is the realistic shape and fails the probe
three times at 30 s.

### Sending a task

Tried on the real broker (scratch runs and the tests).

**A send to a broker that is down raises `kombu.exceptions.OperationalError`, on a closed port and on a hung one.** With the store's 1 s
timeouts and `task_publish_retry_policy = {"max_retries": 0}` a hung port gave up after 1.00 s and a closed port at once. With one retry the hung
port took 2.01 s. The helper catches only this error: a payload JSON cannot hold raises `kombu.exceptions.EncodeError`, which is a bug.

**A task is sent by name.** `send_task(name, args=..., headers=...)` takes top-level headers (`request_id`, `enqueued_at`), which the worker reads as
`task.request.get(...)`. The API imports no task module, so it needs no worker code.

**The instrumentation's producer span ends in the `after_task_publish` signal, and only when the sending process has the task registered** (it looks the
sender's name up in the current app's task registry). With nothing registered (the API) the span's context manager is dropped at once, so the span ends
at the moment of the send and has no duration, but the trace is injected into the headers and the worker's span is its child. With the task registered, a
failed publish leaves the span open, and OpenTelemetry logs `Failed to detach context` at ERROR when it is collected (nine times in one test run). Sentry's
logging integration would turn each into an event while the broker is down. No issue for this in the instrumentation's tracker (searched, 23 Nov).
So the API never imports a task module (`test_jobs.py` fails if it registers one), and the tests send names the pytest process does not register.

**The task's first log line needs `before_start`, not the `task_prerun` signal.** The instrumentation starts the task's span in its own `task_prerun`
receiver; ours is connected at import, so it runs first and its line carried no `trace_id`. `Task.before_start` runs after every prerun receiver, inside the
span, so `JobTask` writes `task_started` there.

**The instrumentation must start after the fork.** `telemetry.start` runs in `worker_process_init`, before the sync engine is built (the instrumentation
wraps the engine's creation). The exporters' threads then belong to the pool process, and the process closes them in `worker_process_shutdown`; without it
the metric reader's last interval is lost (a stop exports `/v1/traces` and `/v1/metrics`, read from a local collector in `test_worker_telemetry.py`).

**`Celery.close()` (5.7.0) only sets its connection pool to `None` and deregisters the app.** It does not close the producer pool's sockets, which close
with the process, so the API does not call it.

**Two workers on one queue in one test run share the work.** The shared workers of `test_worker_process.py` live until the module ends and read the same
`default` queue and database, so a test that starts its own worker in that module can have its task taken by them. It has its own module.

### A failed task send left a span current

**The Celery OpenTelemetry instrumentation makes its producer span current in `before_task_publish` and ends it only in
`after_task_publish`, which Celery never sends when the publish raises** (open-telemetry/opentelemetry-python-contrib
#5372; fixes proposed in #5355 and #5373, none released yet). A send to a broker that is down then left the span
current in the sending thread, and every later span of that thread became its child. Two conditions must meet: the
instrumentation is on (any app start-up turns it on for the process) and the task name is registered in the current
Celery app (a name the process does not know gets its span ended at once, as the issue says). In the tests that made the
leak depend on order: one full run had 177 teardown errors, all on one xdist worker, all after
`test_a_sync_send_to_a_closed_broker...`; the run that added the `no_span_left_current` guard had seen it once.

The send helper (`core/jobs.py`, `_publish`) now publishes inside `contextvars.copy_context().run(...)`: whatever the
hooks make current is dropped when the call returns or raises, and the trace headers are still injected inside the
copy, from the caller's span. `test_a_failed_send_leaves_no_span_current` makes both conditions certain and failed
before the change. The leaked span is still never ended; the fix only keeps it out of the caller's context. Drop the
copy once a release carries the upstream fix.

### Job metrics and the scheduler's reads

**Celery's own ping retries a broker that never answers for about 8 s.** Scratch run (24 Nov): a listening port that accepts and never replies, a sender app with 0.6 s socket timeouts,
`app.control.inspect(timeout=2).ping()` raised `kombu.exceptions.OperationalError` after 7.8 s; with `connection.ensure_connection(max_retries=1)` first it took 3.2 s. The metric SDK gives all
the gauge callbacks 10 s together (`MetricsTimeoutError`), so `JobsMonitor.workers_answering` pings the store first (one timeout, no retry) and a down broker costs about a second per reading.

**redis-py 8.1's sync client built with `Redis(host=...)` retries a timed-out command ten times; built with `Redis.from_url(...)` it does not.** Scratch run against a port that accepts and never answers,
timeouts 0.6 s: `from_url` failed in 0.62 s, with `Retry(NoBackoff(), 0)` in 0.6 s, `Redis(host=...)` in 9.5 s. The scheduler's client is built from the URL (as kombu needs one anyway), so it needs no
`retry=`; a hand break that took the line out changed nothing, which is how this was found.

**A synchronous OpenTelemetry gauge keeps exporting its last value** (`create_gauge().set`), for every attribute set it ever saw. That is what the finder alert needs (a finder that stopped keeps its old
"last run" time, so the gap grows), and it means a test must read its own job's entry, not the whole dict.

**A gauge with the unit `s` gets `_seconds` added by Prometheus, a gauge with a `{task}` style unit gets nothing.** The Jobs gauges put `_seconds` in the name and set no unit, so the name in the
dashboard, the alerts and the code is one string (`test_dashboards.app_metrics()` reads the names from `telemetry.py`).

**A task run with `task.apply()` in the test process fires Celery's signals** (`task_success`, `task_retry`, `task_failure`), so the outcome counter is tested without a worker; the test tasks read their
settings from the environment (`monkeypatch.setenv(settings_env())`), and the app must be built with `build_celery` so the task is registered.

### A late-job alert that could not see daily jobs (29 Nov 2026)

The finder gauges were read over 1 hour. A finder that runs daily or weekly records its reading once, in one worker; when
that worker restarts, the series ends, and an hour later the alert and the dashboard no longer knew the finder existed.
Both now read 7 days.

## Sign-in (Clerk)

### The Clerk webhook and its task

Tried on the real thing (a scratch run and the tests).

**Svix's `Webhook.verify(raw_body, headers)` returns `None` and raises `WebhookVerificationError` for every refusal.** The messages tried: "No matching
signature found" (a changed body or another secret), "Message timestamp too old" and "too new" (the window is 5 minutes each way: 4 min 59 s passes, 5 min 1 s
does not), "Missing required headers". A `svix-signature` header with two signatures (a secret being rotated, Svix sends both) passes when one matches. Header
names are not case sensitive. So the route passes `dict(request.headers)` and reads the body as bytes before anything parses it.

**`Webhook(secret)` raises when the secret is not base64 (a `binascii.Error`, a `ValueError`) or is only `whsec_` (`EmptyWebhookSecretError`, which `svix`
does not export: it is in `standardwebhooks.webhooks`).** A secret without the `whsec_` prefix is accepted. The setting builds one at start to check the shape.
The `.env.example` placeholder must be valid base64, so it has no hyphen in a word and an even length of letters.

**A replay in Clerk's dashboard carries the same `svix-id`** (Svix: the ID "is unique per message but is reused across retries of the same message"; the
replay itself was not tried, there is no Svix account in the tests). Our events table answers a stored ID with 200 and queues nothing, so the runbook deletes
the row before a replay (`docs/runbooks/clerk-webhook-replay.md`).

**The Clerk user ID reached three outputs, and only a real worker found them.** (1) `httpx` writes `HTTP Request: GET .../users/user_...` at
INFO: its logger is now at WARNING. (2) Sentry's `http` breadcrumb holds the URL: `before_breadcrumb` drops breadcrumbs of type `http`. (3)
`structlog.processors.dict_tracebacks` writes each frame's local variables, and Celery's `trace_task` frame holds `args=['user_...']`: the renderer is
`ExceptionDictTransformer(show_locals=False)`. The API's first-sign-in call to Clerk leaked the same way. Only a real process with the ID in its payload and
its whole output (and the event in a Sentry sink) shows this: a test of one logger would not have.
A fourth, only at DEBUG (development): Celery's `celery.pool` logger writes each task's arguments (`TaskPool: Apply ...
'argsrepr': "('user_...',)"`); one app run found 51 such lines. That logger is now at WARNING too.

**Clerk's user list filtered by ID leaves out the IDs it does not have** (tried on the development instance, 29
Nov): `GET /v1/users?user_id=...&limit=500` with 2 real and 497 made-up IDs answered the 2 users and no error; 600 IDs
still fit in the URL. Job 11's daily finder reads it that way, 500 IDs a call (the API's largest `limit`).

**`task.apply()` runs a task with its retries at once, with no wait.** `test_clerk_job.py` counts the calls to Clerk (five for a Clerk that stays unavailable,
one for a refused key) with `respx`; the waits themselves (a random time up to 10, 20, 30 and 30 s) are not run, only declared (`retry_backoff=10`,
`retry_backoff_max=30`, `retry_jitter=True`).

**A worker that loads `accounts.apply_clerk_user_event` needs a visibility timeout above 30 s.** `JobTask` refuses the task at start otherwise (as it should). The runner's own tests run
with 6 s, so they start their workers with `--no-task-modules` (`tests.worker_processes.Job`, `app_tasks=False`); that task's tests pass `app_tasks=True` and 60 s.

### Clerk's ban and unban (28 Nov 2026)

Tried on Clerk's development instance (a scratch run, then the app run), with `clerk-backend-api` 7.1.0.

**`users.ban` and `users.unban` can both be repeated.** A second ban answers 200 with `banned: true`, a second unban 200 with `banned: false`; an
unknown user is a 404 (`SDKError`). Both work on the free plan. So the ban job needs no "already banned" check: it calls the one the row's status asks for.

**A ban ends the user's sessions and refuses their sign-in.** After the worker's ban, a password sign-in at the Frontend API answered 403 with the error
code `user_banned`; after the unban the same sign-in answered 200 `complete`. A session token minted before the ban still verifies offline until it
expires (about 60 s): our auth step answers it 403 `ACCOUNT_SUSPENDED` from the row, which is why the row, not Clerk, makes a suspension work at once.

**A pub/sub message published while a subscriber is reconnecting is lost.** The stream hub therefore checks its streams' accounts in the database once
the store confirms the close channel again, not when the `SUBSCRIBE` is sent: after the confirmation every later publish reaches the copy, and a
suspension committed before it is in the row the check reads.

## Payments (Razorpay)

### The Razorpay client and its breaker

**The `razorpay` SDK (2.0.1) hides what a client needs.** Read in full and tried against a local server (24 Nov): it follows redirects; a 429 and a 400 both raise `BadRequestError` with only the
description, so the HTTP status is lost; an HTML 502 raises a bare `JSONDecodeError` from inside it; it `print`s "Connection failed." and "Request error occurred" on a lost connection or a bad body; and it
forces `verify=` to its own `ca-bundle.crt`, last changed in July 2016. Its retries are off by default (`retry_enabled=False`), and every keyword it is given (`timeout=`, `allow_redirects=`) goes straight
to `requests`. `Client(session=...)` takes our own session, so `RazorpaySession` sets the timeout, the redirect rule and the certificates on every call and raises our typed errors before the SDK's own
`except` blocks (the ones that print) can run.

**pybreaker 1.4.1 and the three things the breaker needs from it:** [ADR 0010](../adr/0010-the-razorpay-breaker-is-pybreaker-with-our-own-storage-and-trial-gate.md). The scratch runs: `call()` serialises 10 threads (10 s against 1 s with `calling()`); `CircuitRedisStorage` never opens with the
store down; half-open through `calling()` lets every thread try.

**Razorpay keeps no receipt unique, whatever its docs say** (live run, 26 Nov, test mode): a second create with the same receipt answered 200 with a new order. The list by receipt
(`GET /v1/orders?receipt=`) was empty one second after a create and listed both orders minutes later. Razorpay's idempotency headers are for payouts, refunds and transfers, not orders. The design was
changed to match; `tests/live/` keeps the fact checked.

**Razorpay's order API** (docs read 24 Nov): `receipt` is "unique", at most 40 characters (a UUID is 36), and "treated as an idempotency key": a second create with the same value is a 400 whose
description says it was already processed. `GET /v1/orders?receipt=` lists by receipt. Manual capture is `payment.capture = "manual"` with `capture_options.manual_expiry_period` in **minutes** (default and
maximum 7200); the page that says so is hidden from the docs' menu, so the live suite checks it on the real test account.

**A test module must not be named after a library it imports.** `tests/razorpay.py` shadowed `import razorpay` (pytest puts `tests/` on the path), and the whole run stopped at import. It is
`tests/fake_razorpay.py`.

**`pytest-httpserver` gives a real server for `requests`:** `HTTPServer(host="127.0.0.1", port=0, threaded=True)` (the fixture's default is not threaded, and a test that sends many calls at once needs
threads). A test that counts what reached it reads `server.log`.

**The sync `requests` session in a thread pool needs a connection for each thread:** `HTTPAdapter(pool_maxsize=...)` is the thread pool's size in the API (and 1 in a worker's pool child); with the default of
10, urllib3 logs "Connection pool is full, discarding connection" and rebuilds the others.

### Settle and Bookings

**The SDK's `payment.capture` writes into a dict every call shares.** Its 2.0.1 source is `def capture(self, payment_id, amount, data={}, **kwargs): data['amount'] = amount`, so a call that
passes no dict changes the default for the next one. Our client passes a new `{"currency": "INR"}` on every call; a test captures two payments and reads both bodies.

**Razorpay's capture refusals have several texts for one fact.** Its capture page (read 26 Nov) lists "This payment has already been captured", "The payment has already been either captured or
voided" and "Payment already done for this order", all 400s. Settle never reads them: after any refused capture it fetches the payment and trusts its `status`. Razorpay itself refuses a second
capture, so two runs at once take the money once.

**An exception Celery cannot pickle reaches the logs as `UnpickleableExceptionWrapper`.** Celery 5.7 makes a task's error picklable before it calls the `task_failure` signal, so `RazorpayRefused`
(its `__init__` has required keyword-only arguments, and pickle rebuilds an error as `cls(*args)`) became the wrapper in our `task_failed` line and would in Sentry. `__reduce__` returns the
function and the arguments that rebuild it; `RazorpayUnavailable` already pickled (its keywords have defaults). A test checks the error the task ends with.

**A Redis broker hands a waiting retry to a second worker after the visibility timeout.** A retry with a countdown is a message the worker holds unacknowledged until its time (Celery's docs,
"Visibility timeout"), so settle waits for Razorpay's `Retry-After` but at most the visibility timeout minus its own 30 s limit (retry waits stay under it).

**`FOR NO KEY UPDATE` on a few rows is planned as a scan in physical order.** Without its `ORDER BY id`, the Seat lock took the rows in insertion order (the index order of the Seats), not by
ID: the test that holds the lower-ID Seat and checks the higher one is still free is the one that sees it.

### The checkout result and the status read

**The SDK's `utility.verify_payment_signature` raises `TypeError` on a non-ASCII signature.** It compares two `str` with `hmac.compare_digest`, which takes only ASCII text (scratch run, 27 Nov:
"comparing strings with non-ASCII characters is not supported"), so a hostile value would be a 500. The request model allows only 64 lowercase hex digits, and the check never sees anything else.
A mismatch raises `SignatureVerificationError`; the client turns it into `False`.

**The signature is checked over the order we stored, never the browser's.** Razorpay's integration steps say so ("Retrieve the `order_id` from your server. Do not use the `razorpay_order_id`
returned by Checkout"). Their worked example (order `order_IEIaMR65cu6nz3`, payment `pay_IH4NVgf4Dreq1l`, the example secret) verifies with plain `hmac` and with the SDK, and is a test.

**In Python's `re`, `$` also matches before a trailing newline.** The shared payment-ID pattern is anchored with `^...$` for Pydantic, so the client keeps `fullmatch`; `match` would accept
`"pay_x\n"`. Pydantic's own pattern check runs after `str_strip_whitespace`, so a trailing newline in a body is stripped before it is checked.

### The Razorpay webhook

**The SDK's `verify_webhook_signature(body, signature, secret)` takes the body as text.** Its 2.0.1 source encodes the text
again as UTF-8 and compares with `hmac.compare_digest` on two `str`, which raises `TypeError` for a non-ASCII signature (a
500). So the client checks the signature is 64 lowercase hex digits first, and decodes the raw body strictly as UTF-8 (the
same bytes come back when the SDK encodes it); a body that is not UTF-8 is not Razorpay's JSON and is refused.

**Razorpay's docs do not give the shape of `x-razorpay-event-id`**, only that it is unique per event and the same on every
retry and replay ("Replay Webhook Events", read 27 Nov). The header is not signed, so its check only keeps junk out of the
table and the logs (`EVENT_ID_PATTERN`, `payments/models.py`).

**A signed event we answer with 400 is retried for 24 hours, then Razorpay switches the whole webhook off** (its "Set Up and
Edit Payments Webhooks" page; an email goes to the alert address). So an event type we do not handle, or a payment with no
order (not one of ours), answers 200; only an event of ours that cannot be read answers 400.

**httpx sends only ASCII header text.** A test of a non-ASCII header sends the bytes (`headers=[(b"name", b"\xc3\xa9")]`),
as a client that is not Razorpay could.

### Reconciliation

**`GET /v1/orders/{id}/payments` answers 200 with no item for an order Razorpay does not know** (test mode, 27 Nov): the
same `{"entity": "collection", "count": 0, "items": []}` as an order nobody paid. So an empty list is an answer, not an
error, and the client has no "not found" branch. Each item is a whole payment entity with `created_at`; a try still in
progress has status `created`. The docs give no order for the items, so the client sorts them by `created_at` itself.

**Postgres uses a partial index whose condition is wider than the query's.** The index of the finder is
`WHERE status = 'created' OR (status = 'paid' AND captured_at IS NULL)`; the finder's own condition adds an age to the
first half. A scratch `EXPLAIN` showed a bitmap scan of the index with the age as a recheck filter (27 Nov), so the index
needs no age in it (an age in an index condition cannot use `now()` anyway).

**`FOR UPDATE` refuses window functions, so the claim's order comes out through `RETURNING`.** The finder marks its rows
in one statement (`WITH due AS (SELECT ... FOR UPDATE SKIP LOCKED) UPDATE ... RETURNING`); an update's `RETURNING` keeps
no order, so it returns each row's old marker and age and the outer `SELECT` sorts by them.

**A test that sends from a worker's code logs `KeyError('visibility_timeout')` from the OpenTelemetry Celery
instrumentation**. Its `before_publish` receiver looks the task up in Celery's *current* app; in the test process
that is Celery's default app, and building it binds the app's `shared_task`s, whose `JobTask.bind` reads a setting the
default app does not have. Celery catches the error and logs it; the send still goes out. Production never meets it: the
API never imports task code, and a real worker and the scheduler run with our app as the current one (an app
run's worker and scheduler logs had no such line). It shows only in tests that import `src.payments.tasks`.

### Refunds (28 Nov 2026)

- **`X-Refund-Idempotency` returns the same refund** (test mode, app run 28 Nov). A create repeated with the task's key
  and the same body (`amount`, `speed`, `receipt`) answered 200 with the first refund's ID, and the payment's refund
  list still held one refund. The refund task's key is `<our payment id>-<refusals>`: one key per try, because a key
  keeps its refund even when Razorpay refuses it.
- **Several partial refunds of one payment** (test mode, payment `pay_U5g4wbxjxP6lFX`, 28 Nov). Razorpay
  accepted a second, third and fourth refund while the first was still `pending`; one paisa over the payment was
  refused ("The total refund amount is greater than the refund payment amount"), and a refund after everything was
  back too ("The payment has been fully refunded already"). A `receipt` used before on the payment is refused
  ("Duplicate receipt found for this refund request.") even with a new idempotency key, so the refund's receipt is
  its key. A 41-character receipt was accepted.
- **A test-mode refund at normal speed is `processed` at once**: the create already answered `"status": "processed"`.
  Live mode takes 5 to 7 working days, so only the live webhook shows the `pending` stage.

## Email, Posters and outside checks

### The email client and Mailpit

**Python's `smtplib` hides the SMTP reply code in three different places** (scratch runs against Mailpit 1.34, 27 Nov).
A refused recipient raises `SMTPRecipientsRefused`, whose code is only inside `.recipients` (`{address: (code, text)}`); a
refused sender raises `SMTPSenderRefused` with `.smtp_code`; a refused login raises `SMTPAuthenticationError` for *any*
reply, a temporary `454` included (the same trap as hermes-agent #144106). The client reads the code and decides by it:
4xx is `EmailUnavailable` (retried), 5xx is `EmailRefused` (never retried). Every `smtplib` error is also an `OSError`, so
the code-reading `except` branches come before the `OSError` one.

**A read that times out becomes `SMTPServerDisconnected`, not `TimeoutError`.** `getreply` catches the `OSError` of a
timed-out read and raises "Connection unexpectedly closed: timed out". The test of a silent server checks the time it
took (more than the timeout, less than twice it) instead of the error's name alone.

**`EmailMessage` refuses CR or LF in a header value itself** (`ValueError: Header values may not contain linefeed or
carriage return characters`), so nothing of ours checks for one. Show and Buyer text that goes into the subject or the
recipient's name is first made one line (whitespace collapsed), so such text still gets its email out.

**Mailpit's chaos is global to the server**, so the tests that set a fault use a second Mailpit (`mailpit-faults`, test
profile only) and share one xdist worker (`xdist_group`). Chaos must be switched on at start (`MP_ENABLE_CHAOS=true`);
`PUT /api/v1/chaos` then sets each trigger's code and probability. `MP_SMTP_AUTH_ACCEPT_ANY` with
`MP_SMTP_AUTH_ALLOW_INSECURE` makes Mailpit take any login over plain SMTP, so the client logs in everywhere, as it must
at Brevo.

**pytest 9.2.0 with pytest-xdist 3.8.0 silently ignores `xdist_group`** (pytest-xdist #1386, pytest #15303): pytest 9.2
made `Node.nodeid` read-only, and xdist still writes the group into `item._nodeid`, which nothing reads any more. The
grouped tests spread over every worker with no error; the fault tests then set faults under each other. pytest is pinned
below 9.2 until a release after xdist 3.8.0 carries the fix (#1388, #1402; release tracked in #1407). A test run shows
the group working when its `-v` lines end in `@mailpit_faults`.

### The Poster store and boto3

Tried against SeaweedFS 4.55 with boto3 1.44.7 (27 Nov 2026).

- **botocore's `max_attempts` counts retries, `total_max_attempts` counts every try.** `max_attempts: 3` made 4 tries.
- **A put waits up to a fixed 1 s for `100 Continue`** before it sends the body (botocore's `AWSConnection`), so on a hung
  store one put try lasts 1 s plus the read timeout. Three tries at a 4 s read are about 15 s; at 10 s they passed the
  proxy's 30 s, so the read is 4 s.
- **SeaweedFS creates a bucket on a put into a missing one** (admin key), where S3 answers `NoSuchBucket`.
- **A restart on kept data took 28 s before writes worked** (`raft.Server: Not current leader`) while `/healthz` said
  healthy: `-master.raftHashicorp`. **A new container address broke every write** (the master saves its address):
  `-ip=posters-store -ip.bind=0.0.0.0`.
- **Real worker processes and memory.** A module-scoped fixture that starts real workers is built once per xdist worker, so
  8 pairs ran at once and filled Docker's 7.7 GB; the container store was OOM-killed and tests failed on DNS errors. Such a
  module carries one `xdist_group`. Building a boto3 client costs about 40 MB a process, so only the `general` worker's
  children build one.

**`docker compose up --wait` exits 1 for a one-shot container that ended with 0** ([docker/compose#10596](https://github.com/docker/compose/issues/10596),
Compose 5.6.0, 28 Nov 2026), unless a started service depends on it with `service_completed_successfully`. The app must
not wait for the Poster store, so `posters-bucket` is in the Compose profile `setup`: `up` leaves it out and `task up`
runs it with `docker compose run --rm`.

### Pillow on the upload path (Pillow 13.0.0, 28 Nov 2026)

- `Image.open` is lazy and runs the decompression bomb check on the header: a warning above about 89 million pixels, an
  error above twice that. A pixel cap of our own is checked right after it, before `load()`.
- **pytest resets the warning filters around every test**, so a filter the app sets at import is not active inside a
  test. It is checked in a fresh `python -c` process.
- A WebP save carries no EXIF, XMP or ICC profile unless passed one; the rotation in EXIF must be applied first.

**At `DEBUG`, botocore and Pillow put secrets and personal data in the log** (seen in the app run, 28 Nov 2026):
`botocore.endpoint` and `botocore.auth` write each request's signed headers, and `PIL.TiffImagePlugin` writes a photo's
EXIF tags and values. Both loggers are held at `WARNING` in `core/logging.py`, whatever the app's level. A new library
on a path that holds a secret or personal data gets one run at `DEBUG` with its output read.

**More Pillow traps on uploaded pictures** (13.0.0, 28 Nov 2026, found in review and reproduced):

- `convert("RGB")` on 16-bit grey (`I;16`) clips: every value over 255 turns white. Scale to 8 bits first.
- An `RGB` PNG can carry one see-through colour (`tRNS`); check `has_transparency_data` for every mode, not only
  when converting from another one.
- `ImageOps.exif_transpose` writes the EXIF block again, and a damaged one raises `struct.error`, `TypeError` or
  `AttributeError`, none of them an `OSError`.
- One 5000 x 5000 upload peaked at 234 MB (RGB) and 330 MB (RGBA) with a copy per size; in place, 139 and 234 MB.

**A streamed answer that fails halfway reaches the client as a broken download, not a short file** (28 Nov
2026). The status and headers are already sent, so the 500 safety net only logs and returns; the server then closes the
connection without ending the chunked body, and `httpx` raises `RemoteProtocolError`
(`tests/test_organizer_buyers.py`, on a real Uvicorn).

### Turnstile and httpx timeouts (28 Nov 2026)

- **A success with a Cloudflare test secret has `hostname: "example.com"` and no `action`** (Cloudflare's testing
  page, and a real call). A server that compares `action` refuses every development request unless it lets the
  *missing* action through for those published secrets, which production must then refuse.
- **A wrong secret key answers HTTP 400** with `invalid-input-secret`; a bad token answers 200 with
  `success: false`. Read the codes, not only the status.
- **httpx's timeouts are per operation** (connect, each read, each write, pool), not for the whole call. A server
  that sends one byte every 0.2 s never trips a 2 s read timeout; `asyncio.timeout` around the call bounds it.

## The queue

### The queue's pauses (28 Nov 2026)

- **pybreaker leaves `open` only inside a call** (1.4.1, `CircuitOpenState.before_call`). Anything that waits for the
  state to become `closed` while it also stops the calls waits for ever. The queue's once-a-second run makes the test
  call itself once the breaker's wait is over.
- **A restart of the store does not drop a browser's stream to the app**, so "the browser rejoins on reconnect" never
  happens by itself. The app closes its open place streams when it sees the store came back empty.
- **A marker written before the pauses would race:** another copy sees the marker, finds no pause and lets people in.
  One script writes both.
- **A second subscription on one stream doubles its wait while the store is down** (a stream waits up to 1 s for each).
  The second one is not waited for when the first one is not there.

### The queue rush under load (30 Nov 2026)

- **Pushing Seat changes to open maps was the first limit.** The same sale passed every latency bar with no seat map
  open (app CPU about 37%) and missed them with 2,000 open (both copies at 100%, one core each). Numbers:
  `loadtest/README.md`.
- **A container's 1,024 open files cap its live streams** at about 976 a copy; the next one is a 502 from Nginx, with
  no line in the app's log.
- **A queue that is full of Buyers who gave up lets almost nobody in** until their 5-minute passes end. A load script
  that gives up on a 503 makes this worse than people do.
- **xk6-sse 0.2.0 on k6 2.4** hands the script an empty client (`client.on` is not a function; phymbert/xk6-sse#90):
  k6 2.4's runtime dereferences one pointer level less. `loadtest/build-k6.sh` builds the open one-line fix.
- **k6's cookie jar sends a `Secure` cookie to `http://127.0.0.1`** (Go treats it as a secure origin).

## Observability

### The collector and the local Grafana stack

Tried on `otel/opentelemetry-collector-contrib` 0.165.0 and `grafana/otel-lgtm` 0.41.1, Docker Desktop on a Mac (aarch64).

**The collector reads Docker's log files on Docker Desktop.** The folder `/var/lib/docker/containers` is inside Docker
Desktop's VM, and a bind mount of that path into the collector container reads it, the same as on a Linux host. The
collector must run as root (`user: "0"`): the folder is readable by root only.

**The `container` log operator fails on a Docker path unless `add_metadata_from_filepath` is `false`.** Its default looks
for a Kubernetes log path and every line failed with "failed to detect a valid log path".

**Docker's file name holds only the container ID.** The json-file driver's `labels` option (set per service in Compose,
`logging.options.labels: com.docker.compose.service`) copies that label into each line's `attrs`, and the operator keeps it.
The docs say this option applies "when starting the Docker daemon"; set on a container it works.

**`tail_sampling` is the way to drop a whole trace.** A `filter` processor drops single spans, so the Redis spans of a
refused request would stay behind. A `drop` policy with one OTTL condition drops the trace; it holds spans in memory for
`decision_wait`. Tried: a trace with status 429 and no route is not stored; a 429 with a route, and a normal trace, are
stored; a span that arrives 9 s after a 5 s `decision_wait` follows its trace's decision in both cases. About 5 KB of memory a
trace: a flood of 30,000 refused traces held the collector at 82 MiB (idle 54 MiB) with `num_traces` at 5,000. A policy
that keeps the rest (`always_sample`) is needed, or every other trace is dropped too.

**The attributes processor deletes by pattern.** `action: delete` with `pattern: <regex>` removes every attribute whose key
matches, on spans, log records and data points. Tried with a span holding `enduser.id`, `http.request.header.authorization`,
`url.query`, `url.path` and `user.email`: all five were gone, the rest stayed.

**FastAPI's request span records the raw path in `url.path`.** Read in `fastapi/telemetry/_asgi.py` (0.162.7). The route
template is in `http.route`; the collector deletes `url.path`.

**Component names changed in 0.165.** `otlphttp` is now `otlp_http` and `filelog` is `file_log`; the old names still work and
log a deprecation warning at start.

**The Grafana image is about 3.8 GB on disk.** Compose runs it in the profile `observability`; `task up` turns the profile on, and a
plain `docker compose up` (the CI jobs) does not pull it. The image has no `curl`; its health check is a `bash` TCP request to
`/ready` on port 13133.

**A development log line is coloured console text, so its `trace_id` cannot be parsed.** The JSON parser skips it. Set
`CONCERT_CORE_LOG_FORMAT=json` to read the fields; staging and production log JSON.

**A resource attribute is not a label.** Prometheus's OTLP receiver (the Grafana image's, and Grafana Cloud's) turns only a
fixed list of resource attributes into labels (`service.name`, `service.instance.id`, `container.name`, `host.name` and a few
more). A `store` set by a `resource` processor reached no series, and the two Redis stores wrote into one. Set it on the data
points with a `transform` processor: `set(datapoint.attributes["store"], "kept")`.

**The `redis` receiver has no "refused writes" metric.** Its list has evicted keys, rejected connections, memory, clients,
commands, hits and misses; a write refused on a full store (`noeviction`) is not there. Count it in the app where the
`OutOfMemoryError` is caught. `redis.maxmemory` is off by default and must be switched on to compare memory with the limit.

**On Docker Desktop the host is its VM.** The `host_metrics` receiver with `/` mounted at `/hostfs` reads the VM, which has a
read-only `/oldroot` (type `erofs`) that is always 100% used: an alert on file system use must select `mode="rw"`.

**The released SQLAlchemy instrumentation refuses SQLAlchemy 2.1.** `opentelemetry-instrumentation-sqlalchemy` 0.66b2 (29 Oct, the
latest) requires `sqlalchemy<2.1.0` and does nothing on 2.1.8 ("falls outside that range"). Its main branch allows 2.1 since 14 Oct
(#5120) and no release has it. `SQLAlchemyInstrumentor().instrument(skip_dep_check=True)` is the library's own switch, and the
spans are right on 2.1.8 (the statement with `$1`, never the value). A test fails if no database span is made; drop the argument when
a release allows 2.1.

**An engine made through a name imported earlier has no query spans.** The instrumentation replaces `sqlalchemy.ext.asyncio.create_async_engine`
on the module; `from sqlalchemy.ext.asyncio import create_async_engine` keeps the original. The engine then had a `connect` span and nothing
else. Call it as `sa_asyncio.create_async_engine(...)` after the instrumentation ran.

**Patch the Redis client class once, not each client.** The rate limiter's `limits` storage and `cashews` each build their own Redis client over
a pool; instrumenting the three clients the app builds missed the limiter, which is the traffic of a refused request.
`RedisInstrumentor().instrument(request_hook=...)` covers every client of the process. Its `db.statement` is already masked in 0.66b2 (`SET ? ?`, `util.py::_format_command_args`), so no argument
(client IPs, device IDs, cache bodies) reaches a span; the hook narrows it to the command name, the design's wording, and the test fails if a later release changes the masking.

**On an `httpx.AsyncClient` a plain function as `request_hook` is silently ignored;** an `async def` one runs. It is how the Clerk user ID
is taken out of a span's URL (`/v1/users/user_...` becomes `/v1/users/{user_id}`).

**The OpenTelemetry API accepts one provider per process.** A second `set_tracer_provider` logs "Overriding of current TracerProvider is not
allowed" and keeps the first. A provider installed after the FastAPI app exists is used from the next request (FastAPI reads the global at request
time), and a meter made at import binds late. Tests install in-memory exporters once per worker and empty them before each test.

**FastAPI's request span records `url.path` and `url.query` as they came** (an email in a query string included), and no exception message
unless its logs are on. The collector deletes both attributes; the app turns FastAPI's own logs off (`telemetry={"logs": False}`) because
its exception log carries the message.

**One read of the in-memory metric reader empties every metric, not the one asked for**  `tests.support.metric_snapshot()` reads once and a
test looks at several metrics in that one snapshot; `metric_points(name)` is for a test that checks one.

**`cashews` wraps the client's own error:** `CacheBackendInteractionError.__cause__` is the redis-py `ConnectionError` or `TimeoutError` (scratch run on a
closed port), so the store-error kind is read from the cause. AnyIO's `to_thread.current_default_thread_limiter()` needs the running loop (it raises
`NoEventLoopError` outside one) and its `borrowed_tokens` is the count of busy threads; an observable gauge's callback runs in the metric reader's
thread, so the limiter is looked up in the lifespan and read there weakly.

**SQLAlchemy's `pool.overflow()` is negative until the pool is used:** it counts from minus the pool size, so the gauge reads `max(0, ...)`.

**Every reload of the dev API is a new process:** the SDK gives each one its own `service.instance.id`, so Prometheus keeps the old gauge series for its
5-minute lookback (seen as 20 extra series after a run of hand breaks that edited `backend/src`). A dashboard panel on a gauge takes the newest series or
sums over an `instance` that is still reporting.

**Dashboards in `grafana/otel-lgtm` 0.41.1 (Grafana 13.3.1):** the image reads every YAML file in
`/otel-lgtm/grafana/conf/provisioning/dashboards/`, so a second provider file sits beside its own list; the dashboard folder is any path (`/otel-lgtm/dashboards/concert`).
Loki has one label, `service_name`; in the console format `detected_level` is `unknown`, in JSON it is `error`/`warning` and `trace_id` and `span_id` are stored beside
the line, which is what makes the "Links" of an opened line (Loki's derived field to Tempo) appear. Grafana loads a panel only when it is in view, so a screenshot of a long dashboard
needs a tall viewport. A counter series that first appears with a value has no earlier sample, so `rate` and `increase` do not count that first jump: the first 5xx of a route
shows only from the second export on (seen: four 503s in one export gave 0% until later ones came).

**After `task up` recreates the API, the edge (Nginx) still points at the old container's address and answers 502:** `docker compose restart edge`.

**Alert rules from files in Grafana 13.3 (tried, not only read):** `GET /api/v1/provisioning/alert-rules` shows what was loaded and
`GET /api/prometheus/grafana/api/v1/rules` the state of each rule (`inactive`, `pending`, `firing`); `POST /api/admin/provisioning/alerting/reload` loads a changed file without a restart,
and a rule that did not change keeps its state through it. A `${VARIABLE}` is expanded in `datasourceUid` but not in an annotation, and `$C` in a math expression is kept as written (`$$C` stays `$$C`).
A rule's `for` starts when it first looks true, so a rule can be `pending` for up to one evaluation (1 minute) before the observer sees it. The stores' receiver sends nothing while a store
is stopped, so a "down" alert reads the app's `concert_health_failed_total`, not the store's own metrics. A rate of a counter that only appears when the first failure happens
cannot see that first jump, so a burst that stops within one export is invisible to `rate`; a failure that lasts minutes is not.

## Tests, Docker and staging

### A test file that failed only after another one (29 Nov 2026)

**`KeyError: 'visibility_timeout'` from `JobTask.bind`, only when a webhook test ran earlier in the same pytest worker.**
A send makes the Celery instrumentation ask `current_app` for the task. In a process with no current app, Celery builds
its default one and keeps it. A task module imported later binds its `shared_task`s to that app too, and the app has no
broker options. The tests now install a default app that has a visibility timeout (`tests/conftest.py`).

### The suite on every core (6 Dec 2026)

- **The trial gate let two test calls out under 16 workers.** pybreaker calls a listener's `state_change` also when a
  breaker only notices a change another process made (`CircuitBreaker.state`: the cached state differs from the
  store). The gate was released by a plain `DEL` on any change but half-open, so a process that read `open`, then built
  its `open` state after another process had gone half-open and taken the gate, deleted that gate; its own `open`
  state then went half-open and took it too. Redis's lock docs name this mistake ("using just DEL is not safe as a
  client may remove another client's lock"). The gate is now redis-py's `Lock`: a token per taker, released by a
  compare-and-delete script.
- **redis-py's `Lock` keeps its token only for the thread that built the object** (`thread_local=True`, the default):
  `release()` from another thread raises `AttributeError: '_thread._local' object has no attribute 'token'`, not
  `LockError` (redis-py 8.1.0; #656, #3540). `TrialGate` builds one `Lock` per thread, so a thread that never took the
  gate gets `LockError` and does nothing.
- **Two more tests read another worker's state at 16 workers.** The test accounts were numbered per worker
  (`user_buyer_5@example.org` in every worker), and all workers share one Mailpit, so an email test found another
  worker's message to "its" address: the worker's name is now part of each account. The store's script cache belongs to
  the whole server, not to a database number: another worker loaded the reserve script again between a test's
  `SCRIPT FLUSH` and its check. The three tests that empty the cache share one worker (`SCRIPT_CACHE_GROUP`), and
  `forget_scripts` flushes until the scripts are gone.
- **A Sentry test recorded another test's leftover.** Sentry's client is one per process, so a test's recorder also
  gets what an earlier test of the same worker leaves: OpenTelemetry's `Failed to detach context` (logged at ERROR
  when a stream closed by the garbage collector ends its span in another asyncio task; opentelemetry-python #2606).
  Production's Sentry has no such issue in 90 days. The Sentry tests count only their own request's events
  (`Recording.of(request_id)`).
- **Sub-second bounds on a hung store failed under load** (0.3 s timeouts, bound 0.5 s, 1.2 s measured). The three
  "one timeout, not one per check" tests use 2 or 3 s timeouts, so the right and wrong times are seconds apart.

### A bind mount keeps real user IDs on Linux

On a Linux host with Docker Engine, a container that writes into a mounted folder writes as its own user ID. The dev image
runs as 10001, so it cannot create files in a folder owned by the developer (mode 755). Docker Desktop's VM hid this. The
commands that write into the repository (`task format`, `task email-preview`, a new Alembic revision) run with
`--user "$(id -u):$(id -g)"`; commands that only read keep the image's user.

### Staging's edge and image (30 Nov 2026)

- Nginx's `proxy_next_upstream` retries `error timeout` by default and has no time limit. With two app copies and
  `proxy_read_timeout 30s`, a slow call waited 30 s on one copy and 30 s on the other. `proxy_next_upstream_timeout 30s`
  ends it at 30 s and still moves a request off a copy that cannot be reached.
- With every app copy stopped, a request in the first seconds gets 504 (the connect times out: the network still holds
  the old address); later ones get 502 (`Host is unreachable`, then `no live upstreams`). Both carry the same body code
  and `Retry-After`.
- The live streams are signed in by the `__session` cookie, never an `Authorization` header: a check of a stream sends
  the cookie.
- `docker compose pull` fails on an image that exists only on the machine; `--policy missing` skips what is there.
