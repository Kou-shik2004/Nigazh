#!/usr/bin/env bash
# The queue rush and live map run: frees the Seats, runs rush.js with the stand-in for Razorpay and Turnstile, then
# checks the queue's order (order.py). `ONLY=isolation` runs the second Show's load alone, with no queue.
# Environment: see rush-prepare.sh and rush.js; LOADTEST_NOFILE (65536) and LOADTEST_CRITICAL_CONCURRENCY (32) are
# this run's settings. verify.sh after it.
# Usage: loadtest/rush.sh [k6 arguments]
set -uo pipefail
cd "$(dirname "$0")/.."

export FAKE_OUTSIDE=1
export LOADTEST_NOFILE=${LOADTEST_NOFILE:-65536}
export LOADTEST_CRITICAL_CONCURRENCY=${LOADTEST_CRITICAL_CONCURRENCY:-32}
export K6_BIN=loadtest/bin/k6
if [ ! -x "$K6_BIN" ]; then loadtest/build-k6.sh || exit; fi
if [ "${ONLY:-}" != isolation ]; then export PREPARE=loadtest/rush-prepare.sh; fi

loadtest/reset.sh || exit
loadtest/run.sh rush.js "$@"
k6_status=$?
folder=$(cat loadtest/runs/latest)
order_status=0
if [ "${ONLY:-}" != isolation ]; then
  python3 loadtest/order.py "$folder" | tee "$folder/order.txt"
  order_status=${PIPESTATUS[0]}
fi
echo "run: $folder, k6 exit $k6_status, order.py exit $order_status"
[ "$k6_status" -eq 0 ] && [ "$order_status" -eq 0 ]
