# Read by run.sh after the fresh start (PREPARE) in the demo run: opens Show 1001's queue countdown, prints where the
# real Buyer joins, and starts what records the queue and the kept store while k6 runs (as rush-prepare.sh).
# Environment: OPEN_IN, seconds from now until booking opens (180).
show="md5('loadtest-show-1001')::uuid"
sql() { dc exec -T postgres psql -U concert -d concert -At -v ON_ERROR_STOP=1 -c "$1" </dev/null; }

sql "UPDATE show SET queue_enabled = true, booking_opens_at = now() + interval '${OPEN_IN:-180} seconds'
     WHERE id = $show" >/dev/null
OPEN_AT_MS=$(sql "SELECT (extract(epoch FROM booking_opens_at) * 1000)::bigint FROM show WHERE id = $show")
show_id=$(sql "SELECT $show")
export OPEN_AT_MS
echo "$OPEN_AT_MS" >"$folder/opens_at"
# The demo has no scripted bots (order.py then skips their check).
: >"$folder/bots.txt"
echo "$show_id" >"$folder/show_id"
echo
echo "The Show: http://localhost:8080/shows/$show_id"
echo "Booking opens at $(date -d "@$((OPEN_AT_MS / 1000))" '+%H:%M:%S') ($(date -u -d "@$((OPEN_AT_MS / 1000))" '+%H:%M:%S UTC')):"
echo "join the queue before then to get a raffle place."
echo

docker compose -f docker-compose.yml -f docker-compose.staging.yml logs --follow --no-log-prefix \
  api worker worker-critical scheduler > >(grep --line-buffered -E 'queue_joined|queue_admitted|queue_place_dropped' \
  >"$folder/queue.jsonl") &
extra_pids+=($!)
loadtest/rush-watch.sh "$folder" "$show_id" &
extra_pids+=($!)
