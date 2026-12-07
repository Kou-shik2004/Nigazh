# Background work late

Warning. One of three things, for 2 minutes:

- a task has waited more than 10 minutes in a queue other than `critical` (`concert_jobs_queue_oldest_age_seconds`);
- a finder (a scheduled job that looks for due rows) has missed three of its runs
  (`concert_jobs_finder_last_run_seconds` against `concert_jobs_finder_every_seconds`);
- the scheduler has stopped reporting. No data counts as firing: the scheduler reads every queue every 30 s, so
  silence means it is not running.

The `critical` queue (settling payments) has its own, louder alert: [Payments stuck](payments-stuck.md).

Commands below use `dc` from [production-data.md](production-data.md).

## What Buyers notice

Emails (tickets, reminders) arrive late. A refund takes longer to show. A change made in Clerk (a new email address)
reaches our copy late. Booking, paying and browsing do not wait for these queues.

## Check first

1. Which part fired, on the Jobs dashboard: "Oldest waiting task, per queue" names the late queue; "Finders: time since
   the last run" names the finder; "Workers answering, general" at 0 means nobody works the queue.
2. Are the workers alive: `dc ps worker scheduler`. `dc logs --tail 100 worker`: a task that fails again and again
   shows as `task_failed` (error) or `task_retried` (warning) lines with its `task_name`. A task that never ends is cut
   by its time limit and shows as a failure.
3. Is the broker up: if [Store down](store-down.md) or [Kept store full](kept-store-full.md) fire too, fix that first.
   Workers cannot take tasks from a stopped or full kept store.
4. One slow task or a flood: "Tasks waiting, per queue". A long queue with workers answering is a burst (a big email
   batch); a short queue with an old task is one task stuck behind others.
5. If only the finder or the silence part fired: `dc logs --tail 100 scheduler`. One scheduler runs at a time; while it
   is down, no finder runs and no queue number is recorded.

## Recover

- Workers down or unhealthy: `dc restart worker`. The restarter timer (`concert-restart-unhealthy.timer`) looks every 5 s
  and restarts an unhealthy one by itself; one that keeps failing its ping needs its log read. A task that was running
  is handed out again after the broker's visibility timeout (5 minutes), so none is lost.
- A task that fails every time (a bug, a provider that refuses): fix the cause. The finders queue the work again from
  its database row, so no task needs queuing by hand.
- A burst: it drains by itself. If it does not drain within an hour, raise `CONCERT_CORE_WORKER_CONCURRENCY` (2 in
  production) in `docker-compose.production.yml` and deploy. Each worker process holds a database connection.
- Scheduler down: `dc restart scheduler`. The next run of each finder catches up, because each one works from the rows
  that are due.
