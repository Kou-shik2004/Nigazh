# Payments paused

Critical. Razorpay's circuit breaker has been open for 5 minutes in at least one process
(`concert_breaker_state{client="razorpay"}` at 2). The breaker opens after `CONCERT_PAYMENTS_BREAKER_FAIL_MAX` (5)
Razorpay calls in a row failed or timed out, and every process shares its state through the kept store. While it is
open, no call goes to Razorpay. After `CONCERT_PAYMENTS_BREAKER_RESET_SECONDS` (30) the next call goes out as a single
test call, and a success closes the breaker
([ADR 0010](../adr/0010-the-razorpay-breaker-is-pybreaker-with-our-own-storage-and-trial-gate.md)).

Commands below use `dc` from [production-data.md](production-data.md).

## What Buyers notice

Starting a payment answers 503 `PAYMENTS_UNAVAILABLE` ("Payments are unavailable, try again.", with `Retry-After`).
A Buyer keeps their Seats until the Reservation ends. A Buyer who had already paid waits on "Confirming your payment…":
the settle task retries, then reconciliation tries every minute. Money is captured only after its Seats are booked, so
nobody is charged for a ticket they do not get. Browsing and reserving still work.

## Check first

1. Is Razorpay down: Razorpay's status page (status.razorpay.com). An outage there is the usual cause.
2. What the calls answered: "Server and stores", "Razorpay calls by outcome" (`unavailable`: a refused connection, a
   timeout, a 429 or a 5xx; `error`: Razorpay refused our request) and "Razorpay call duration" (calls near the 4 s
   read timeout are timing out). In the logs, `dc logs --tail 200 api worker-critical`: `razorpay_call` lines carry the
   operation, the outcome and the seconds, and `breaker_opened` marks the moment it opened.
3. Our side: every call `unavailable` while Razorpay's status is green points at our network (DNS, the server's
   outbound connection). Every call `error` points at the keys (`CONCERT_PAYMENTS_RAZORPAY_KEY_*`). This shows whether
   the API container reaches Razorpay at all:

   ```bash
   dc exec api python -c "import httpx; print(httpx.get('https://api.razorpay.com/v1/').status_code)"
   ```

4. The kept store: the breaker's shared state lives there. `breaker_store_lost` lines mean each process decided alone;
   [Store down](store-down.md) fires too then.

## Recover

- Razorpay is down: wait for it. The breaker tests Razorpay only when a call arrives (a Buyer starting a payment, a
  settle retry, reconciliation with work to do), so with no payment traffic it stays open after Razorpay is back and
  this alert keeps firing. Once Razorpay's status is green, close it with one test-mode call that makes a ₹1 order
  nobody pays (an unpaid order charges no one):

  ```bash
  dc run --rm --no-deps api python -c "import uuid; from decimal import Decimal; from src.core import config, stores; from src.payments import client; s = config.load_settings(); c = client.build_client(s.payments, stores.build_sync_kept_client(s.core), connections=1); c.create_order(payment_id=uuid.uuid4(), amount=Decimal('1.00'), capture_window_minutes=60); print(c.breaker.current_state)"
  ```

  It prints `closed`. Reconciliation then settles the payments made during the outage.
- Our network or keys: fix the cause (DNS, a firewall rule, the key in the parameter store and a deploy). The next
  call closes the breaker; the command above makes one.

The alert clears when no process reports the breaker open. Write down what failed in the
[incident log](incident-log.md), and fix this page if a step was wrong.
