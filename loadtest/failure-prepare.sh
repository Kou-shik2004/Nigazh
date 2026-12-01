# Read by run.sh after the fresh start (PREPARE), for failures.sh: opens Show 13's queue countdown, starts the probe
# and the log follower, and times the fault. Uses run.sh's `folder`, `dc` and `extra_pids`, and from failures.sh:
# shellcheck disable=SC2154 # `folder` is run.sh's
# PART, FAULT, BASELINE, DURING, AFTER and `inject`, `undo`, `queue_snapshot`.
show13="md5('loadtest-show-13')::uuid"
sql() { dc exec -T postgres psql -U concert -d concert -At -v ON_ERROR_STOP=1 -c "$1" </dev/null; }

open_in=45
sql "UPDATE show SET queue_enabled = true, booking_opens_at = now() + interval '$open_in seconds'
     WHERE id = $show13" >/dev/null
OPEN_AT_MS=$(sql "SELECT (extract(epoch FROM booking_opens_at) * 1000)::bigint FROM show WHERE id = $show13")
show13_id=$(sql "SELECT $show13")
export OPEN_AT_MS
export AFTER_OPEN=$((BASELINE + DURING + AFTER))
export RUN_FOR=$((open_in + AFTER_OPEN))
export HOLD="${RUN_FOR}s"

# Warnings and errors of the app's processes, without the line every load-test sign-in writes.
dc logs --follow --no-log-prefix --since 1s api worker worker-critical scheduler \
  > >(grep --line-buffered -E '"level": ?"(warning|error|critical)"|queue_admitted|Traceback|^[A-Za-z.]*Error' |
    grep --line-buffered -v load_test_key_used >"$folder/logs.jsonl") &
extra_pids+=($!)

(
  export LOAD_TEST_KEY ISSUER RAZORPAY_KEY_SECRET
  LOAD_TEST_KEY=$(env_value CONCERT_ACCOUNTS_LOAD_TEST_KEY)
  ISSUER=$(env_value CONCERT_ACCOUNTS_CLERK_ISSUER)
  RAZORPAY_KEY_SECRET=$(env_value CONCERT_PAYMENTS_RAZORPAY_KEY_SECRET)
  # From 10 s after the opening: the first let-ins are past.
  sleep $((open_in + 10))
  exec python3 loadtest/probe.py "$folder/probe.jsonl" $((AFTER_OPEN - 10))
) &
extra_pids+=($!)

# The containers to break: failures.sh passes them as words (an array does not reach a child script).
# shellcheck disable=SC2034 # read by inject and undo
read -ra targets <<<"$TARGETS"
(
  # A snapshot that fails must never stop the fault from being undone.
  set +e
  at() { echo "{\"t\": $(date +%s.%3N), \"event\": \"$1\"}" >>"$folder/fault.jsonl"; }
  sleep $(((OPEN_AT_MS - $(date +%s%3N)) / 1000 + BASELINE))
  queue_snapshot before "$show13_id"
  at inject
  inject
  at injected
  sleep "$DURING"
  at undo
  undo
  at undone
  queue_snapshot after "$show13_id"
  sleep 20
  queue_snapshot later "$show13_id"
) >"$folder/fault.txt" 2>&1 &
extra_pids+=($!)
