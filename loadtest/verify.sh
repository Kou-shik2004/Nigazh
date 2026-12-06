#!/usr/bin/env bash
# After a write run: waits until no payment is still being settled, then checks the stored state
# (verify.sql) and that the stand-in captured each Booking's money exactly once.
# Environment: WAIT, the longest wait in seconds (900: a Seat lock ends after 5.5 minutes and
# reconciliation runs every minute).
set -euo pipefail
. "$(dirname "$0")/lib.sh"

sql() { dc exec -T postgres psql -U concert -d concert -At -v ON_ERROR_STOP=1 -c "$1" </dev/null; }
loadtest_shows="show_id IN (SELECT md5('loadtest-show-' || n)::uuid FROM generate_series(1, 1001) AS n)"
deadline=$((SECONDS + ${WAIT:-900}))
while true; do
  open=$(sql "SELECT count(*) FROM payment WHERE $loadtest_shows
              AND (status = 'created' OR (status = 'paid' AND captured_at IS NULL))")
  [ "$open" -eq 0 ] && break
  if ((SECONDS >= deadline)); then
    echo "$open payments still not settled after ${WAIT:-900} s" >&2
    break
  fi
  echo "waiting: $open payments to settle"
  sleep 10
done

failed=0
dc exec -T postgres psql -U concert -d concert -v ON_ERROR_STOP=1 <loadtest/verify.sql || failed=1

stats=$(dc exec -T fake-outside python -c \
  "import urllib.request; print(urllib.request.urlopen('http://127.0.0.1:8000/stats').read().decode())" </dev/null)
# Only the load test's Buyers pay through the stand-in: a real Buyer of the demo run pays Razorpay's test mode.
bookings=$(sql "SELECT count(*) FROM booking b JOIN payment p ON p.id = b.payment_id JOIN account a ON a.id = b.account_id
                WHERE p.$loadtest_shows AND a.clerk_user_id LIKE 'loadtest\\_%'")
echo "stand-in: $stats, Bookings: $bookings"
captures=$(printf '%s' "$stats" | sed 's/.*"captures": \([0-9]*\).*/\1/')
if [ "$captures" -ne "$bookings" ]; then
  echo "captures ($captures) and Bookings ($bookings) differ" >&2
  failed=1
fi
if [ "$open" -ne 0 ]; then failed=1; fi
exit "$failed"
