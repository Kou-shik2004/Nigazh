# Defences busy

Warning. In the last 5 minutes the rate limits refused ten times more requests a second than in the 6 hours before, and more than one a minute (`concert_ratelimit_refused_total`).
A quiet system going from 0 to 2 refusals does not fire it.

It also fires when more than 10 webhook requests a minute (the rate over the last 5 minutes) had a signature that did not match (`concert_webhook_refused_total`,
both endpoints together: Clerk's `POST /api/webhooks/auth-provider` and Razorpay's `POST /api/webhooks/payment-gateway`; "Check first" 4 and "Recover" say what
to do). Real events from Clerk or Razorpay are never refused, so a burst means a wrong secret or someone sending forged events.

It also fires when the CAPTCHA was skipped in every minute of the last 10 (`concert_degraded_total{path="captcha_skipped"}`): Cloudflare
Turnstile could not be reached (a timeout, a 5xx or its 429), so the queue join and the reserve step's new CAPTCHA after odd behaviour
(a reserve within 2 seconds of the let-in, or from a data-center network) let Buyers on without it (3.13). "Check first" 5 and "Recover" say what to do.

## What Buyers notice

Most Buyers notice nothing: the limits refuse a client that sends too many requests. A shared address (an office, a mobile network) can see its own Buyers refused with 429 `RATE_LIMITED`.
While the CAPTCHA is skipped, Buyers notice nothing either: the widget's token is not checked, and they join and reserve as usual. What is lost is
the check against scripts; the other defences still hold (verified accounts, the rate limits, the ticket limit, 2 accounts per device per
Show, the grab-and-release cap).

## Check first

1. **Who is refused.** In Grafana Explore on Prometheus: `sum by (group, key_kind) (rate(concert_ratelimit_refused_total[5m]))`.
   `ip` or `no_cookie` (group `all`): one address, or many Buyers behind one. `account` or `device` with a group (`reserve`, `seat_map`...): one signed-in account or device hammering a route.
   `global` (reserve): all Buyers together passed the cap on a route bots abuse.
2. **Is the service hurt.** The Overview: request rate, "Many errors", latency. A refusal is cheap; the limits doing their job is the good case.
3. **Who it is.** IP-limit refusals write no log line (a flood must not fill the logs). The edge's access log has the address: `docker compose logs edge | tail`; in production CloudFront's logs.
   Account and device refusals are warnings with the request ID in Loki.
4. **Is it a webhook, and whose.** `sum by (provider) (increase(concert_webhook_refused_total[5m]))`: `clerk` or `razorpay`. Each refusal is a
   `webhook_signature_refused` warning with its `provider`, the request ID and address in Loki; the body is never logged. Clerk's dashboard (Webhooks,
   the endpoint, Message Attempts) or Razorpay's (Test or Live mode, Account & Settings, Webhooks, the endpoint's delivery log) shows the same requests
   as failed with 400 when the cause is our secret.

5. **Is it the CAPTCHA, and why.** `sum by (path) (increase(concert_degraded_total{path="captcha_skipped"}[10m]))`. Each skip is a
   `captcha_skipped` warning in Loki with its `action` (`queue_join` or `reserve`) and `reason` (a timeout's name, a 5xx or 429
   status, `internal-error`). The calls by outcome: `sum by (outcome) (increase(concert_outside_call_duration_seconds_count{client="turnstile"}[10m]))`.
   Cloudflare's status page (Turnstile) says whether it is their outage.

## Recover

- A real sale peak or one busy office: nothing to do; if Buyers complain, raise that group's limit in the settings (`CONCERT_CORE_*_LIMIT_PER_MINUTE`) and redeploy.
- One address or account that is abusing: block it at the edge (CloudFront or the host's firewall); an account can be suspended by an Admin.
- If the kept store is down the limits are not applied at all (they fail open): fix "Store down" first.
- CAPTCHA skipped: if Cloudflare reports a Turnstile outage, nothing to do; the alert resolves itself 10 minutes after the calls work
  again. If Cloudflare is fine, the reason in the warnings says which: a timeout from every app copy is our outbound network
  (the host's DNS or firewall); a 429 is Turnstile's limit on our site key (a large sale; Cloudflare's dashboard shows the
  site's usage). A wrong or rotated `CONCERT_QUEUE_TURNSTILE_SECRET_KEY` does not fire this alert: Turnstile answers it with an
  error code that is our own fault, so the join and the reserve fail (500, "Many errors") instead of letting Buyers through.
  If a bot wave is under way while it is skipped, raise the guard elsewhere: lower the
  reserve limit (`CONCERT_CORE_RESERVE_LIMIT_PER_MINUTE`), or turn the Show's queue on (the Admin's switch, 3.8).
- Note the new normal. The alert compares with the last 6 hours, so a long attack becomes normal after 6 hours: read the panel, not only the alert.
- Webhook signatures: if Clerk's dashboard shows its own messages failing with 400, the signing secret in `CONCERT_ACCOUNTS_CLERK_WEBHOOK_SECRET` is not the
  endpoint's (rotated, or copied from another endpoint): copy it again, redeploy, and replay the failed messages (`clerk-webhook-replay.md`). If Clerk shows
  nothing failing, the requests are not Clerk's: nothing is stored or queued for them, so the harm is only the noise; block the address at the edge.
- Razorpay's: if its dashboard shows real deliveries failing with 400, `CONCERT_PAYMENTS_RAZORPAY_WEBHOOK_SECRET` is not the one typed into the endpoint, or a
  change of it was half done: follow `rotate-razorpay-webhook-secret.md`. Razorpay retries for 24 hours and then switches the webhook off, so fix it within
  the day; payments are not lost meanwhile (reconciliation asks Razorpay every minute, 3.7 step 5), and Razorpay's dashboard can replay the failed events
  (`razorpay-webhook-replay.md`). If Razorpay shows nothing failing, the requests are forged: nothing is stored or queued for them; block the address at the edge.

