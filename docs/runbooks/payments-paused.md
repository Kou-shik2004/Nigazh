# Payments paused

Critical. Razorpay's circuit breaker has been open for 5 minutes (`concert_breaker_state{client="razorpay"}` at 2 in any process).
The breaker opens after `CONCERT_PAYMENTS_BREAKER_FAIL_MAX` (5) Razorpay calls in a row failed or timed out, and its state is shared by
every process through the kept store. While it is open, no call goes to Razorpay; after `CONCERT_PAYMENTS_BREAKER_RESET_SECONDS` (30)
the next call is one test call (half-open), and a success closes it.

## What Buyers notice

Starting a payment answers 503 `PAYMENTS_UNAVAILABLE` ("Payments are unavailable, try again.", with `Retry-After`). A Buyer keeps
their Seats until the Reservation ends. A Buyer who had already paid waits on "Confirming your payment…": the settle task retries,
then reconciliation tries every minute. Nothing is captured without its Seats booked, so no one is charged for a ticket they do not get.
Browsing and reserving still work.

## Check first

1. **Is Razorpay down.** Razorpay's status page (status.razorpay.com). An outage there is the usual cause; then wait (see Recover).
2. **What the calls answered.** "Server and stores": "Razorpay calls by outcome" (`unavailable`: refused connection, a timeout,
   a 429 or a 5xx; `error`: Razorpay refused our request) and "Razorpay call duration" (calls near the read timeout of 4 s are
   timing out). `docker compose logs --tail 200 api worker-critical`: `razorpay_call` lines carry the operation, the outcome and
   the seconds; `breaker_opened` marks the moment it opened.
3. **Our side, not Razorpay's.** Every call `unavailable` while Razorpay's status is green points at our network (DNS, the host's
   outbound connection); every call `error` points at the keys (a change of `CONCERT_PAYMENTS_RAZORPAY_KEY_*`). A call from the API
   container shows whether Razorpay can be reached at all:
   `docker compose exec api python -c "import httpx; print(httpx.get('https://api.razorpay.com/v1/').status_code)"`.
4. **The kept store.** The breaker's shared state lives there; `breaker_store_lost` lines mean each process decided alone. "Store down" fires too then.

## Recover

- **Razorpay is down:** wait for its return. The breaker tests Razorpay only when a call arrives (a Buyer starting a payment, a settle
  retry, reconciliation with work to do): the first call 30 s or more after it opened goes out as the test, and a success closes it.
  With no payment traffic it stays open after Razorpay is back, and this alert keeps firing (the 09-09 run: still open after 8 quiet
  minutes; one call closed it, and the alert cleared 2 minutes later). Once Razorpay's status is green, close it with one test-mode
  call that makes a ₹1 order nobody pays (an unpaid order charges no one and costs nothing):
  `docker compose run --rm --no-deps api python -c "import uuid; from decimal import Decimal; from src.core import config, stores; from src.payments import client; s = config.load_settings(); c = client.build_client(s.payments, stores.build_sync_kept_client(s.core), connections=1); c.create_order(payment_id=uuid.uuid4(), amount=Decimal('1.00'), capture_window_minutes=60); print(c.breaker.current_state)"`
  It prints `closed`. Payments paid during the outage are settled by reconciliation.
- **Our network or keys:** fix the cause (DNS, a firewall rule, the key in the secret store); the next call closes the breaker (the
  command above makes one).
- The alert resolves when no process reports the breaker open. Write down what failed and fix this page if a step was wrong.
