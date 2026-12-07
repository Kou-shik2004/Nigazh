# Payments stuck

Critical. For 1 minute, one of three things: the `critical` queue's oldest task has waited more than 2 minutes
(`concert_jobs_queue_oldest_age_seconds{queue="critical"}`), no worker on that queue answers the scheduler's ping
(`concert_jobs_workers_answering{group="critical"}` at 0), or the scheduler has stopped reporting. No data counts as
firing, because the scheduler also runs reconciliation: without it nothing repairs a payment.

The `critical` queue carries only the settle task, which books the Seats of a paid payment and captures the money. It
has its own worker, `worker-critical`.

Commands below use `dc` from [production-data.md](production-data.md).

## What Buyers notice

A Buyer who paid sees "Confirming your payment…" for longer and gets no ticket yet. Their money is only held by the
bank, not taken: it is captured after the Seats are booked. If the wait outlasts the Reservation and its 30 s grace, the
payment fails, is never captured, and the bank releases the money ("We could not finish your booking. Your money will
return by itself."). Browsing, reserving and starting a payment still work.

## Check first

1. Which part fired, on the Jobs dashboard: "Workers answering, critical" at 0 means no worker; "Oldest waiting task,
   per queue" shows the `critical` queue's age. No new points on either means the scheduler stopped.
2. Is the worker alive: `dc ps worker-critical scheduler`. `dc logs --tail 100 worker-critical`: a settle that fails
   again and again shows as `task_retried` and `task_failed` lines with `task_name` `payments.settle_payment`.
3. Is the broker up: the tasks wait in the kept store. If [Store down](store-down.md) or
   [Kept store full](kept-store-full.md) fire too, fix that first.
4. Is Razorpay the cause: if [Payments paused](payments-paused.md) fires too, each settle waits for the breaker and
   retries. Follow that page.
5. One slow task or a flood: "Tasks waiting, per queue". A long `critical` queue with the worker answering is a burst
   (a big sale).

## Recover

- Worker down or unhealthy: `dc restart worker-critical`. The restarter timer restarts an unhealthy one by itself;
  one that keeps failing its ping needs its log read. A task that was running is handed out again after the
  visibility timeout (5 minutes), so none is lost.
- Scheduler stopped: `dc restart scheduler`. Within a minute, reconciliation queues one settle for every payment still
  `created` after 2 minutes, and for every `paid` one whose capture is not confirmed. Nothing needs sending by hand.
- A burst: let it drain while the oldest task stays under the Reservation's time. The critical worker runs 1 task at a
  time in production (`CONCERT_CORE_CRITICAL_WORKER_CONCURRENCY` in `docker-compose.production.yml`); raise it with
  the database's connections in mind, as each worker process holds one.

The alert clears when the oldest task is back under 2 minutes and a worker answers. Write down what failed in the
[incident log](incident-log.md), and fix this page if a step was wrong.
