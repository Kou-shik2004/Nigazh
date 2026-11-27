# Payments stuck

Critical. The `critical` queue's oldest task has waited more than 2 minutes (`concert_jobs_queue_oldest_age_seconds{queue="critical"}`),
or no worker on that queue answers the scheduler's ping (`concert_jobs_workers_answering{group="critical"}` at 0), or the scheduler
stopped reporting (no data fires it: the scheduler also runs reconciliation, so then nothing repairs a payment). Waits 1 minute.
The `critical` queue carries only the settle task (3.7 step 3), on its own worker, `worker-critical`.

## What Buyers notice

A Buyer who paid sees "Confirming your payment…" for longer than usual and gets no ticket yet. Their money is only blocked, not taken:
it is captured after the Seats are booked. If the wait outlasts the Reservation and its 30 s grace, the payment fails, is never
captured, and the bank returns the money by itself ("We could not finish your booking. Your money will return by itself.").
Browsing, reserving and starting a payment still work.

## Check first

1. **Which part fired.** The Jobs dashboard: "Workers answering, critical" at 0 means no worker; "Oldest waiting task, per queue"
   shows the `critical` queue's age. No new points at all on either means the scheduler stopped.
2. **Is the worker alive.** `docker compose ps worker-critical scheduler autoheal`. A restarting or unhealthy container is the usual cause.
   `docker compose logs --tail 100 worker-critical`: a settle that fails again and again shows as `task_retried` and `task_failed` lines
   with `task_name` `payments.settle_payment`.
3. **Is the broker up.** The tasks wait in the kept store. If "Store down" or "Kept store full" fire too, fix that first (their runbooks):
   no worker can take a task from a stopped or full store.
4. **Is Razorpay the cause.** If "Payments paused" fires too, each settle waits for the breaker and retries: follow that runbook.
5. **One slow task or a flood.** "Tasks waiting, per queue": a long `critical` queue with the worker answering is a burst (a big sale);
   the worker's concurrency is `CONCERT_CORE_CRITICAL_WORKER_CONCURRENCY` (2 to start).

## Recover

- **Worker down or unhealthy:** `docker compose restart worker-critical` (autoheal restarts an unhealthy one by itself; one that keeps
  failing its ping needs its log read). A task that was running is handed out again after the visibility timeout (5 minutes), so none is lost.
- **Scheduler stopped:** `docker compose restart scheduler`. Within a minute reconciliation queues one settle for every payment still
  `created` after 2 minutes, and for every `paid` one whose capture is not confirmed (3.7 step 5): nothing needs to be sent by hand.
- **A burst:** let it drain while the oldest task stays under the Reservation's time; raise the critical worker's concurrency only with
  the database's connections in mind (each worker process holds one).
- The alert resolves when the oldest task is back under 2 minutes and a worker answers. Write down what failed and fix this page if a step was wrong.
