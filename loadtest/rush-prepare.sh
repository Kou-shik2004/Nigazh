# Read by run.sh after the fresh start (PREPARE): opens Show 13's queue countdown, and starts what records the queue
# and the kept store while k6 runs. Environment: OPEN_IN, seconds from now until booking opens (150); RESTART_AT,
# seconds after the opening at which one app copy is restarted.
show13="md5('loadtest-show-13')::uuid"
sql() { dc exec -T postgres psql -U concert -d concert -At -v ON_ERROR_STOP=1 -c "$1" </dev/null; }

sql "UPDATE show SET queue_enabled = true, booking_opens_at = now() + interval '${OPEN_IN:-150} seconds'
     WHERE id = $show13" >/dev/null
OPEN_AT_MS=$(sql "SELECT (extract(epoch FROM booking_opens_at) * 1000)::bigint FROM show WHERE id = $show13")
show_id=$(sql "SELECT $show13")
export OPEN_AT_MS
echo "$OPEN_AT_MS" >"$folder/opens_at"
# The scripted bots' account IDs, for order.py (rush.js: buyers 40001 to 40040).
sql "SELECT id FROM account WHERE clerk_user_id IN
     (SELECT 'loadtest_' || n FROM generate_series(40001, 40040) AS n)" >"$folder/bots.txt"

docker compose -f docker-compose.yml -f docker-compose.staging.yml logs --follow --no-log-prefix \
  api worker worker-critical scheduler > >(grep --line-buffered -E 'queue_joined|queue_admitted|queue_place_dropped' \
  >"$folder/queue.jsonl") &
extra_pids+=($!)
loadtest/rush-watch.sh "$folder" "$show_id" &
extra_pids+=($!)
if [ -n "${RESTART_AT:-}" ]; then
  (
    sleep $(((OPEN_AT_MS - $(date +%s%3N)) / 1000 + RESTART_AT))
    echo "$(date -u +%FT%TZ) restarting concert-staging-api-2" | tee "$folder/restart.txt"
    docker restart concert-staging-api-2 >/dev/null
  ) &
  extra_pids+=($!)
fi
