# Razorpay webhook: replay an event

Use this when Razorpay's dashboard shows deliveries to `POST /api/webhooks/payment-gateway` that failed for good (a wrong secret
for a day, the app down for a day), or when Razorpay emailed that it switched the webhook off after 24 hours of failures.

## What it means

Razorpay sends `payment.authorized`, `payment.captured` and `payment.failed`. The endpoint checks the signature, queues the settle
task (job 1) for our payment of that order, stores the event's ID and answers 200 (3.7 step 4). The settle task asks Razorpay
for the payment itself, so an event only says "look at this payment now".

So nothing is lost when events are: the reconciliation job (3.7 step 5) asks Razorpay every minute about every payment still
`created` after 2 minutes and every booked one whose capture is not confirmed, and settles it (or fails it, once its Reservation's
Seat locks are gone with nothing authorised). A replay only makes a payment settle sooner than reconciliation would.

## Check first

1. **Is the webhook on.** Razorpay's dashboard (Test or Live mode, Account & Settings, Webhooks): a switched-off webhook says so.
   Fix the cause first (the secret: `rotate-razorpay-webhook-secret.md`; the app: its own alerts), then switch it on again.
2. **Which events.** The endpoint's delivery log lists each event with its response code and its event ID.
3. **Did we store it.** A delivery that our endpoint answered 200 is done: its ID is in our table, and a replay of it is answered
   200 and does nothing (Razorpay's "Replay Webhook Events" page: a replay keeps the same `x-razorpay-event-id`).
   `docker compose exec postgres psql -U concert -d concert -c "SELECT * FROM razorpay_webhook_event WHERE event_id = '<id>'"`
   (on a deployed release, the same statement as the migration user).

## Recover

1. For events that failed (not 200): select them in Razorpay's dashboard (Webhooks, the endpoint, the failed events) and replay
   them. They are handled like new events.
2. For an event we answered 200 whose settle later failed (a `task_failed` line for `payments.settle_payment`): wait one minute,
   reconciliation settles it. To replay it anyway, delete its row first (`DELETE FROM razorpay_webhook_event WHERE event_id = '<id>'`),
   then replay it. Settling twice is safe: a payment already `paid` or `failed` is left as it is.
3. **Check.** `GET /api/v1/payments/{id}` (or `SELECT status FROM payment WHERE gateway_order_id = '<order id>'`) is `paid` or
   `failed`, and the log has `webhook_event_received` for the event.
