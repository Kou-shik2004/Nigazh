#!/usr/bin/env bash
# The same start for every run (standard 14): new app containers and empty stores. Staging only: it
# drops every Seat lock, queue place and waiting job. Postgres keeps its rows.
set -euo pipefail
. "$(dirname "$0")/lib.sh"

dc stop api worker worker-critical scheduler
store_cli cache-store FLUSHALL
store_cli kept-store FLUSHALL
# FAKE_OUTSIDE=1 (the write and rush runs): a new stand-in for Razorpay and Turnstile with no orders, and the app
# pointed at it. Without it the stand-in is removed and the app calls the real ones.
dc rm --stop --force fake-outside fake-turnstile fake-clerk
if [ -n "${FAKE_OUTSIDE:-}" ]; then
  dc up --detach --no-deps --wait fake-outside
  export LOADTEST_RAZORPAY_URL=http://fake-outside:8000
  export LOADTEST_TURNSTILE_URL=http://fake-outside:8000/turnstile/v0/siteverify
  # The failure runs break Razorpay, Turnstile and Clerk one at a time, so each has its own stand-in.
  if [ -n "${FAULT_STANDINS:-}" ]; then
    dc up --detach --no-deps --wait fake-turnstile fake-clerk
    export LOADTEST_TURNSTILE_URL=http://fake-turnstile:8000/turnstile/v0/siteverify
    export LOADTEST_CLERK_URL=http://fake-clerk:8000/v1
  fi
fi
dc up --detach --force-recreate --no-deps --wait --scale api="${API_COPIES:-2}" api worker worker-critical scheduler
curl --fail --silent --show-error --retry 10 --retry-delay 2 --retry-all-errors http://127.0.0.1:8080/api/health
echo
