#!/usr/bin/env bash
# The same start for every run (standard 14): new app containers and empty stores. Staging only: it
# drops every Seat lock, queue place and waiting job. Postgres keeps its rows.
set -euo pipefail
. "$(dirname "$0")/lib.sh"

dc stop api worker worker-critical scheduler
store_cli cache-store FLUSHALL
store_cli kept-store FLUSHALL
# FAKE_RAZORPAY=1 (the write runs): a new stand-in with no orders, and the app pointed at it. Without
# it the stand-in is removed and the app calls Razorpay.
dc rm --stop --force fake-razorpay
if [ -n "${FAKE_RAZORPAY:-}" ]; then
  dc up --detach --no-deps --wait fake-razorpay
  export LOADTEST_RAZORPAY_URL=http://fake-razorpay:8000
fi
dc up --detach --force-recreate --no-deps --wait --scale api="${API_COPIES:-2}" api worker worker-critical scheduler
curl --fail --silent --show-error --retry 10 --retry-delay 2 --retry-all-errors http://127.0.0.1:8080/api/health
echo
