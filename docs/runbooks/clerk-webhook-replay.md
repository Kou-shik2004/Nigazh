# Clerk webhook: replay an event

Use this when a person's email or name on our `account` row is out of step with Clerk, or when job 14
(`accounts.apply_clerk_user_event`) failed its last try. There is no alert for one failed task; the signs are a Sentry
error whose transaction is `accounts.apply_clerk_user_event`, a `task_failed` line in the logs with that `task_name`,
or a person who says their changed email is not shown.

## What it means

Clerk sends `user.created`, `user.updated` and `user.deleted` through Svix. The endpoint (`POST /api/webhooks/auth-provider`) checks the
signature, queues job 14 with only the user's ID, stores the event's ID and answers 200. The job then reads the user from
Clerk and writes the email and name on our row (3.22). The job retries a Clerk outage five times over about two minutes;
after that it fails and nothing else repairs the row **until that user's next event**.

Nothing is lost for good: Svix keeps the message, and the job reads Clerk's state at the time it runs, so a late replay
writes the current state, never an old one.

## Check first

1. **Is Clerk answering now.** Open Clerk's dashboard (Users) and one user. If Clerk itself is down, wait: the job
   fails again while it is.
2. **Which user.** The `task_failed` line has the request ID of the request that queued it; the Clerk user ID is
   **not** in any log, error or trace on purpose (personal data). Find the user by email in Clerk's dashboard, or the
   failed message in Clerk's webhook dashboard (below), whose body names the user.
3. **Which message.** Clerk's dashboard, Webhooks, the endpoint, Message Attempts. A message that the endpoint answered
   with 200 is shown as succeeded even when the job failed later: look at the time of the Sentry error and open the
   messages sent just before it.

## Recover

1. **Free the event's ID.** A replay carries the same event ID (`svix-id`; Svix says an ID "is reused across retries of
   the same message"), and the endpoint answers a stored ID with 200 and queues nothing. Delete the row first. The ID
   is on the message in Clerk's dashboard (a `msg_...` value):
   `docker compose exec postgres psql -U concert -d concert -c "DELETE FROM clerk_webhook_event WHERE event_id = 'msg_XXXX'"`
   (on a deployed release, the same statement as the migration user). Deleting a row that is not there changes nothing.
2. **Replay the message** in Clerk's webhook dashboard (the message, Replay, "Resend"). The endpoint handles it like a
   new event: job 14 runs and the row follows Clerk.
3. **Check.** `SELECT email, name FROM account WHERE email = '...'` shows Clerk's values within seconds.

If the person's row does not exist at all, they have never signed in: nothing to repair, the first sign-in makes it
(3.22).

## If it keeps failing

- A refused key (the job fails at once, one try, a `ClerkErrors` error in Sentry): the Clerk secret key in the settings
  is wrong or was rotated. Fix `CONCERT_ACCOUNTS_CLERK_SECRET_KEY`, redeploy, replay.
- Every event answers 400 `INVALID_SIGNATURE` in Clerk's dashboard: the signing secret in
  `CONCERT_ACCOUNTS_CLERK_WEBHOOK_SECRET` is not the endpoint's. Copy it again from the endpoint's page ("Signing
  Secret"), redeploy, and replay the failed messages. Each refusal is a `webhook_signature_refused` warning in the logs
  and counts in `concert_webhook_refused_total`.
- Every event answers 503: the job queue (the kept store) is down; see "Store down". Svix retries on its own schedule.

## A deleted user who is still on our row

`user.deleted` queues job 11 (`accounts.delete_account`), which erases the person (email, name, Clerk ID; the status
becomes `deleted`) and keeps every Booking, payment and Show. It asks Clerk first and does nothing for a user Clerk
still has. A lost event or a task that gave up needs no replay: the daily finder (`accounts.find_deleted_accounts`,
21:00 UTC) compares every account that still has a Clerk ID with Clerk's user list and queues the job for each user
Clerk no longer has, so the person is erased within a day. To erase sooner, replay the message as above.
