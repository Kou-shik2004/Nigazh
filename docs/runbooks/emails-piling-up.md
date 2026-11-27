# Emails piling up

Warning. More than 50 emails have waited unsent for 30 minutes (`concert_emails_outbox{count="unsent"}`, its lowest value over the
last 30 minutes, across scheduler restarts), or today's sent count (`concert_emails_outbox{count="sent_today"}`) has reached the daily cap
(`concert_emails_daily_cap`, 300 from the setting `CONCERT_NOTIFICATIONS_DAILY_CAP`). The scheduler reads them from the `email` table
every 30 s. The day is the India day: the count starts again at midnight IST.

## What Buyers notice

Ticket emails and reminders arrive late; an Organizer waits longer for the decision email. Nothing else changes: a Booking still shows "Booked", and its
tickets are on "My tickets" and in the PDF download at once (3.13, "Email provider": we tell Buyers nothing different).

## Check first

1. **Which part fired.** The Jobs dashboard, "Emails today against the cap": "sent today" at the "daily cap" line is the cap part;
   "unsent now" above 50 is the other.
2. **Cap reached, or its backlog.** Expected in a big sale (3.20: about 2,000 ticket emails in minutes go out over the next days). The
   rows past the cap wait for the next India day (`next_attempt_at` at midnight IST), tickets first, then refund and decision emails, then
   reminders. A backlog bigger than one day's cap keeps "unsent now" above 50 on the days after, while "sent today" climbs to the cap again
   each morning: that is the cap, not the provider. Look at what is waiting:
   `SELECT kind, status, count(*) FROM email WHERE status IN ('ready', 'failed', 'sending') GROUP BY 1, 2;`
3. **Provider down or refusing.** `docker compose logs worker --tail 200`: `email_failed` lines name the row, the kind and the reason
   (never the address). `unavailable` is a temporary refusal or a lost connection (retried); `refused` is permanent (a 5xx reply: a bad
   address or a blocked sender). Brevo's status page and its dashboard ("Transactional", "Logs") show whether it is the relay.
4. **The workers.** If "Background work late" fires too, the workers or the scheduler are down, and nothing sends: follow that runbook first.
5. **The relay's login.** A wrong or revoked SMTP key fails every send, of every kind, while Brevo's status page is green. Brevo's
   "SMTP & API" page shows whether the key is still active.

## Recover

- Cap reached: nothing to do; the rows go out from midnight IST in the order of 3.20. If Buyers complain that ticket emails are days late,
  3.20's "Change it when" applies: a pay-per-email provider (only the client settings change).
- Provider down: nothing to do; the finder (job 6) claims the rows again every minute, with a doubling wait between rounds, until the relay
  answers. After 6 rounds (`email_failed` with `last_round: true`) a row stays `failed` with `unavailable`; once the relay is back, put
  such rows back with
  `UPDATE email SET status = 'ready', tries = 0, next_attempt_at = now() WHERE status = 'failed' AND failure_reason = 'unavailable';`
- Wrong SMTP key: put the right key in the server's settings (`CONCERT_NOTIFICATIONS_SMTP_PASSWORD`) and redeploy; then the line above.
- Permanent refusals (`refused`): these rows are never sent again by themselves. Read Brevo's log for the reason; a bad address is the
  person's, and their tickets are on "My tickets".
