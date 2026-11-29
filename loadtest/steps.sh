#!/usr/bin/env bash
# The step run: A3's Buyers, each step's all arriving within ARRIVAL seconds (an assumption), from a
# fresh start each, up to the first failing step.
# Usage: loadtest/steps.sh [Buyers ...]
set -euo pipefail
. "$(dirname "$0")/lib.sh"

arrival=${ARRIVAL:-60}
[ $# -gt 0 ] || set -- 1000 5000 10000 25000 50000 150000
for buyers; do
  rate=$(((buyers + arrival / 2) / arrival))
  echo "=== $buyers Buyers in $arrival s: $rate a second"
  if ! RATE=$rate LABEL="$buyers-in-${arrival}s" loadtest/run.sh step.js; then
    echo "=== $buyers Buyers did not pass"
    break
  fi
  echo "=== $buyers Buyers passed"
done
