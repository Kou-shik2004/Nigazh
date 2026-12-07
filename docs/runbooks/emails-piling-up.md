# Emails piling up

Warning. More than 50 emails have waited unsent through the last 30 minutes (`concert_emails_outbox{count="unsent"}`,
its lowest value over that time), or today's sent count (`concert_emails_outbox{count="sent_today"}`) has reached the
daily cap (`concert_emails_daily_cap`: 300, the setting `CONCERT_NOTIFICATIONS_DAILY_CAP`). The scheduler reads both
from the `email` table every 30 s. The day is the India day: the count starts again at midnight IST.

Commands below use `dc` from [production-data.md](production-data.md).

## What Buyers notice

Ticket emails and reminders arrive late; an Organizer waits longer for a decision email. Nothing else changes: a
Booking still shows "Booked", and its tickets are on "My tickets" and in the PDF download at once.

## Check first

1. Which part fired: Jobs dashboard, "Emails today against the cap". The sent count at the cap line is the cap part;
   more than 50 unsent is the other.
2. The cap and its backlog: expected after a big sale (a sold-out Show sends far more than 300 ticket emails). Rows
   past the cap wait for the next India day: tickets first, then refund and decision emails, then reminders. A backlog
   bigger than one day's cap keeps more than 50 unsent on the days after, while the sent count climbs to the cap each
   morning: that is the cap, not the provider. What is waiting, as the read-only user:

   ```sql
   SELECT kind, status, count(*) FROM email WHERE status IN ('ready', 'failed', 'sending') GROUP BY 1, 2;
   ```

3. Provider down or refusing: `dc logs --tail 200 worker`. `email_failed` lines name the row, the kind and the reason
   (never the address). `unavailable` is a temporary refusal or a lost connection, retried; `refused` is permanent (a
   5xx reply: a bad address or a blocked sender). Brevo's status page and its dashboard ("Transactional", "Logs") show
   whether it is the relay.
4. The workers: if [Background work late](background-work-late.md) fires too, the workers or the scheduler are down
   and nothing sends. Follow that page first.
5. The relay's login: a wrong or revoked SMTP key fails every send while Brevo's status page is green. Brevo's
   "SMTP & API" page shows whether the key is active.

## Recover

- Cap reached: nothing to do; the rows go out from midnight IST in the order above. If ticket emails are days late,
  the fix is a pay-per-email provider, which changes only the client settings.
- Provider down: nothing to do. The email finder claims the rows again every minute, with a doubling wait between
  rounds, until the relay answers. After 6 rounds (`email_failed` with `last_round: true`) a row stays `failed` with
  `unavailable`. Once the relay is back, put those rows back with the migration user
  ([production-data.md](production-data.md#change-rows-when-a-runbook-asks-for-it)):

  ```sql
  UPDATE email SET status = 'ready', tries = 0, next_attempt_at = now()
  WHERE status = 'failed' AND failure_reason = 'unavailable';
  ```

- Wrong SMTP key: put the right key in `app/CONCERT_NOTIFICATIONS_SMTP_PASSWORD`
  ([production-secrets.md](production-secrets.md#a-key-made-in-a-dashboard)) and deploy, then run the statement above.
- Permanent refusals (`refused`) are never sent again by themselves. Read Brevo's log for the reason. A bad address is
  the person's own; their tickets are on "My tickets".
