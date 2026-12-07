# Defences busy

Warning. One of three things, for 1 minute:

- Rate limits: in the last 5 minutes the limits refused ten times more requests a second than in the 6 hours before,
  and more than one a minute (`concert_ratelimit_refused_total`). A quiet system going from 0 to 2 refusals does not
  fire it.
- Webhook signatures: more than 10 webhook requests a minute had a signature that did not match
  (`concert_webhook_refused_total`, Clerk's `POST /api/webhooks/auth-provider` and Razorpay's
  `POST /api/webhooks/payment-gateway` together). Real events from Clerk or Razorpay always match, so a burst means a
  wrong secret or forged events.
- CAPTCHA skipped: in every minute of the last 10, Cloudflare Turnstile could not be reached (a timeout, a 5xx or its
  429), so the queue join and the reserve step's CAPTCHA let Buyers on without the check
  (`concert_degraded_total{path="captcha_skipped"}`).

Commands below use `dc` from [production-data.md](production-data.md).

## What Buyers notice

Most Buyers notice nothing: the limits refuse a client that sends too many requests. A shared address (an office, a
mobile network) can see its own Buyers refused with 429 `RATE_LIMITED`. While the CAPTCHA is skipped, Buyers notice
nothing either; what is lost is the check against scripts. The other defences still hold: verified accounts, the rate
limits, the ticket limit per Buyer, 2 accounts per device per Show, and the cap on grabbing and releasing Seats.

## Check first

1. Who is refused, in Grafana Explore on Prometheus:

   ```promql
   sum by (group, key_kind) (rate(concert_ratelimit_refused_total[5m]))
   ```

   `ip` or `no_cookie` (group `all`): one address, or many Buyers behind one. `account` or `device` with a group
   (`reserve`, `seat_map`...): one signed-in account or one device hammering a route. `global` (`reserve`): all Buyers
   together passed the cap on a route bots abuse.
2. Is the service hurt: the Overview's request rate, error share and latency. A refusal is cheap; limits doing their
   job is the good case.
3. Who it is: neither the app nor the edge proxy logs a 429, so a flood cannot fill the logs. CloudFront's access logs,
   in the S3 bucket `concert-logs-<account id>`, have every request with its address. Account and device refusals are
   warnings with the request ID in Loki.
4. Is it a webhook, and whose:

   ```promql
   sum by (provider) (increase(concert_webhook_refused_total[5m]))
   ```

   Each refusal is a `webhook_signature_refused` warning in Loki with its `provider`, the request ID and the address;
   the body is never logged. If the cause is our secret, Clerk's dashboard (Webhooks, the endpoint, Message Attempts) or
   Razorpay's (Account & Settings, Webhooks, the endpoint's delivery log) shows the same requests failing with 400.
5. Is it the CAPTCHA, and why:

   ```promql
   sum by (outcome) (increase(concert_outside_call_duration_seconds_count{client="turnstile"}[10m]))
   ```

   Each skip is a `captcha_skipped` warning in Loki with its `action` (`queue_join` or `reserve`) and `reason` (a
   timeout's name, a 5xx or 429 status, `internal-error`). Cloudflare's status page says whether Turnstile is down.

## Recover

- A real sale peak or one busy office: nothing to do. If Buyers complain, raise that group's limit
  (`CONCERT_CORE_*_LIMIT_PER_MINUTE`) and deploy.
- One address or account abusing the site: block the address in the server's firewall or at CloudFront; an Admin can
  suspend an account.
- If the kept store is down, the limits are not applied at all: fix [Store down](store-down.md) first.
- Clerk's webhook: if Clerk's dashboard shows its own messages failing with 400, `CONCERT_ACCOUNTS_CLERK_WEBHOOK_SECRET`
  is not the endpoint's signing secret. Copy it again, deploy, and replay the failed messages
  ([clerk-webhook-replay.md](clerk-webhook-replay.md)). If Clerk shows nothing failing, the requests are not Clerk's:
  nothing is stored or queued for them, so block the address.
- Razorpay's webhook: if real deliveries fail with 400, `CONCERT_PAYMENTS_RAZORPAY_WEBHOOK_SECRET` is not the one in
  the endpoint, or a change of it was half done: follow [rotate-razorpay-webhook-secret.md](rotate-razorpay-webhook-secret.md).
  Razorpay retries for 24 hours and then switches the webhook off, so fix it within the day. Payments are not lost
  meanwhile (reconciliation asks Razorpay every minute), and failed events can be replayed
  ([razorpay-webhook-replay.md](razorpay-webhook-replay.md)). If Razorpay shows nothing failing, the requests are
  forged: block the address.
- CAPTCHA skipped: during a Turnstile outage, nothing to do; the alert clears 10 minutes after the calls work again.
  If Cloudflare is fine, the warnings' reason says which: a timeout from every app copy is our outbound network; a 429
  is Turnstile's limit on our site key during a large sale. If a bot wave arrives while the check is skipped, lower the
  reserve limit (`CONCERT_CORE_RESERVE_LIMIT_PER_MINUTE`) or turn the Show's queue on (the Admin's switch).

A wrong or rotated `CONCERT_QUEUE_TURNSTILE_SECRET_KEY` does not fire this alert: Turnstile answers it with an error
that is our own fault, so the join and the reserve fail with 500 ([Many errors](many-errors.md)) instead of letting
Buyers through.

The alert compares with the last 6 hours, so an attack that lasts longer than that starts to read as normal. Read the
panel, not only the alert.
