#!/usr/bin/env bash
# The demo run (V1.1 ticket 10; `task demo`): staging sized to this machine (demo.yml), Show 1001's countdown, 10,000
# Buyers (demo.js), then the money check (verify.sh), the queue's order (order.py), the Tickets' email times, what
# the run cost the machine (demo-report.py), and the export of its metrics, logs and traces (export.sh), all in
# `loadtest/runs/<id>-demo/`. Staging goes back to its own shape at the end.
# Environment: API_COPIES (the size step's pick, loadtest/README.md, Demo run), LOADTEST_SPACE_INSIDE (350),
# LOADTEST_CRITICAL_CONCURRENCY (32), LOADTEST_WORKER_CONCURRENCY (2), OPEN_IN (180 s of countdown), demo.js's own;
# DEMO_ORGANIZER_EMAIL, a real approved Organizer on staging who then owns the Show (the Organizer recording);
# NO_EXPORT=1 and KEEP_DEMO_STACK=1 for the size step (demo-size.sh).
# Usage: loadtest/demo.sh [k6 arguments]
set -uo pipefail
cd "$(dirname "$0")/.."

export LOADTEST_OVERLAY=loadtest/demo.yml
export FAKE_OUTSIDE=1
export LOADTEST_NOFILE=${LOADTEST_NOFILE:-65536}
# The size step's pick (6 Dec, loadtest/README.md, Demo run): 6 copies, 350 inside, 2 email tasks.
export API_COPIES=${API_COPIES:-6}
# The design's own space (3.8): 500 a copy let the whole space in at once at the opening and overloaded every size.
export LOADTEST_SPACE_INSIDE=${LOADTEST_SPACE_INSIDE:-350}
# 32 settle tasks as the rush run; the general worker at the app's own 4. With 64 and 16 the two workers took 10 GB of
# the 30 (one process a task); with 8 general tasks the Tickets' emails (each with its QR codes) took 2 to 3.7 of the
# 12 app CPUs from the opening on, and the API copies got the rest (the size step, 6 Dec).
export LOADTEST_CRITICAL_CONCURRENCY=${LOADTEST_CRITICAL_CONCURRENCY:-32}
export LOADTEST_WORKER_CONCURRENCY=${LOADTEST_WORKER_CONCURRENCY:-2}
# The global caps (3.9) in staging's ratio for 2 copies: join and reserve 50 a copy, payment start 25 (demo.yml). At
# the opening the queue lets a whole space in at once, and their reserves and payments come within the 3 to 20 s of
# picking: caps sized for 2 copies refused them (the trial runs, 6 Dec).
export LOADTEST_JOIN_CAP=${LOADTEST_JOIN_CAP:-$((50 * API_COPIES))}
export LOADTEST_RESERVE_CAP=${LOADTEST_RESERVE_CAP:-$((50 * API_COPIES))}
export LOADTEST_START_PAYMENT_CAP=${LOADTEST_START_PAYMENT_CAP:-$((25 * API_COPIES))}
export LABEL=${LABEL:-demo}
export K6_BIN=loadtest/bin/k6
. loadtest/lib.sh

echo "== the machine: $(nproc) CPUs; memory and disk:"
free -g | head -2
df -h . | tail -1
echo "== $API_COPIES API copies, $LOADTEST_SPACE_INSIDE inside, $LOADTEST_CRITICAL_CONCURRENCY settle tasks," \
  "$LOADTEST_WORKER_CONCURRENCY general tasks; caps a second: join $LOADTEST_JOIN_CAP, reserve $LOADTEST_RESERVE_CAP," \
  "payment start $LOADTEST_START_PAYMENT_CAP"

restore() {
  [ -n "${KEEP_DEMO_STACK:-}" ] && return
  echo "== staging back to its own shape"
  LOADTEST_OVERLAY='' FAKE_OUTSIDE='' API_COPIES=2 LOADTEST_SPACE_INSIDE='' LOADTEST_CRITICAL_CONCURRENCY='' \
    LOADTEST_WORKER_CONCURRENCY='' LOADTEST_JOIN_CAP='' loadtest/fresh.sh >/dev/null
  LOADTEST_OVERLAY='' dc up --detach --wait postgres edge lgtm >/dev/null
}
trap restore EXIT

if [ ! -x "$K6_BIN" ]; then loadtest/build-k6.sh || exit; fi
# The overlay's Postgres, Nginx and Prometheus settings (a container whose settings changed is recreated).
dc up --detach --wait postgres edge lgtm || exit
if [ "$(dc exec -T postgres psql -U concert -d concert -At -c \
  "SELECT count(*) FROM show WHERE id = md5('loadtest-show-1')::uuid" </dev/null)" != 1 ]; then
  loadtest/seed.sh || exit
fi
dc exec -T postgres psql -U concert -d concert -q -v ON_ERROR_STOP=1 <loadtest/demo-seed.sql || exit
# The Organizer recording (Koushik, 7 Dec): a real Organizer account owns the Show, so its Organizer page shows the
# sale's numbers live. Without DEMO_ORGANIZER_EMAIL the made-up load-test Organizer owns it.
if [ -n "${DEMO_ORGANIZER_EMAIL:-}" ]; then
  # Read from stdin: psql fills in `:'email'` (quoted) there, never in `-c`.
  owner=$(echo "SELECT a.id FROM account a JOIN organizer_profile p ON p.account_id = a.id
                WHERE lower(a.email) = lower(:'email') AND a.role = 'organizer' AND p.status = 'approved';" |
    dc exec -T postgres psql -U concert -d concert -At -v ON_ERROR_STOP=1 -v email="$DEMO_ORGANIZER_EMAIL") || exit
  [ -n "$owner" ] || { echo "No approved Organizer with the email $DEMO_ORGANIZER_EMAIL on staging" >&2; exit 1; }
else
  owner=$(dc exec -T postgres psql -U concert -d concert -At -c "SELECT md5('loadtest-organizer-0')::uuid" </dev/null)
fi
dc exec -T postgres psql -U concert -d concert -q -v ON_ERROR_STOP=1 -c \
  "UPDATE show SET organizer_id = '$owner' WHERE id = md5('loadtest-show-1001')::uuid" </dev/null || exit

loadtest/reset.sh || exit
start=$(date +%s)
PREPARE=loadtest/demo-prepare.sh loadtest/run.sh demo.js "$@"
k6_status=$?
folder=$(cat loadtest/runs/latest)
echo "$API_COPIES $LOADTEST_SPACE_INSIDE" >"$folder/size"

loadtest/verify.sh >"$folder/verify.txt" 2>&1
verify_status=$?
tail -3 "$folder/verify.txt"
python3 loadtest/order.py "$folder" >"$folder/order.txt"
order_status=$?
cat "$folder/order.txt"

# From the Booking to its Tickets' email sent (Mailpit catches it), in seconds.
dc exec -T postgres psql -U concert -d concert -At -F ' ' -c "
  SELECT count(*), count(e.sent_at),
         round(percentile_cont(0.5) WITHIN GROUP (ORDER BY extract(epoch FROM e.sent_at - b.created_at))::numeric, 1),
         round(percentile_cont(0.95) WITHIN GROUP (ORDER BY extract(epoch FROM e.sent_at - b.created_at))::numeric, 1),
         round(max(extract(epoch FROM e.sent_at - b.created_at))::numeric, 1)
  FROM email e JOIN booking b ON b.id = e.booking_id JOIN payment p ON p.id = b.payment_id
  WHERE e.kind = 'ticket' AND p.show_id = md5('loadtest-show-1001')::uuid" </dev/null >"$folder/emails.txt"

python3 loadtest/demo-report.py "$folder" | tee "$folder/report.txt"
if [ -z "${NO_EXPORT:-}" ]; then loadtest/export.sh "$folder" "$start" "$(date +%s)"; fi
echo "run: $folder, k6 exit $k6_status, verify.sh exit $verify_status, order.py exit $order_status"
[ "$k6_status" -eq 0 ] && [ "$verify_status" -eq 0 ] && [ "$order_status" -eq 0 ]
