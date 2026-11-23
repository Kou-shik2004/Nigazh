# Background work late

Warning. A task has waited more than 10 minutes in a queue other than `critical` (`concert_jobs_queue_oldest_age_seconds`), or a finder
has missed three of its runs (`concert_jobs_finder_last_run_seconds` against `concert_jobs_finder_every_seconds`), or the scheduler
has stopped reporting (no data counts as firing: the scheduler reads every queue every 30 s, so silence means it is not running).
The `critical` queue (payments) is left out here on purpose: it gets its own, louder alert with the settle task (B8).

## What Buyers notice

Emails (tickets, reminders) arrive late. A refund takes longer to show. A change in Clerk (a new email address) is slow to reach our copy.
Booking, paying and browsing are not affected: they do not wait for these queues.

## Check first

1. **Which part fired.** The Jobs dashboard: "Oldest waiting task, per queue" says which queue is late; "Finders: time since the last run" says which finder missed runs;
   "Workers answering, general" at 0 says nobody is working the queue.
2. **Are the workers alive.** `docker compose ps` (worker, scheduler, autoheal): a restarting or unhealthy container is the usual cause.
   `docker compose logs worker --tail 100`: a task that fails over and over shows as `task_failed` (error) or `task_retried` (warning) lines
   with its `task_name`. A task that never ends is cut by its time limit and shows as a failure.
3. **Is the broker up.** "Store down" and "Kept store full" firing too: the workers cannot take tasks from a full or stopped kept store;
   fix that first (their runbooks).
4. **Is it one slow task or a flood.** "Tasks waiting, per queue" (queue length): a long queue with workers answering is a burst (a big email batch);
   a short queue with an old task is one task stuck behind others.
5. **The scheduler.** If only the finder part or the silence part fired: `docker compose logs scheduler`. One scheduler runs at a time;
   if it is down no finder runs and no queue number is recorded.

## Recover

- Workers down or unhealthy: `docker compose restart worker` (autoheal restarts an unhealthy one by itself; a worker that keeps failing its
  ping needs its log read). A task that was running is run again after the visibility timeout (5 minutes), so none is lost.
- A task that fails every time (a bug, a provider that refuses): fix the cause; the finders put the work back from its database row
  (3.12), so no task needs queuing by hand.
- A burst: nothing to do, it drains. If it does not drain in an hour, add a worker process
  (`CONCERT_CORE_WORKER_CONCURRENCY`, redeploy).
- Scheduler down: `docker compose restart scheduler`. Missed finder runs are caught up by the next run, because each finder works from rows
  that are due.
