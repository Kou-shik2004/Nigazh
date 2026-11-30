#!/usr/bin/env bash
# Takes the load test's Shows back to unsold, before a write run: the app and the jobs are stopped
# (fresh.sh starts them again), then their payments and Bookings are removed. Staging only.
set -euo pipefail
. "$(dirname "$0")/lib.sh"

dc stop api worker worker-critical scheduler
dc exec -T postgres psql -U concert -d concert -v ON_ERROR_STOP=1 <loadtest/reset.sql
