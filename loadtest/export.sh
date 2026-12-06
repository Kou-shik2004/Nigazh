#!/usr/bin/env bash
# After the demo run (V1.1 ticket 10): keeps what staging's Grafana stack holds about the run in its folder, so the run
# can be looked at again after the stack's 7 days are gone (Koushik, 6 Dec).
# - prometheus/: a snapshot of Prometheus's whole store (the admin API, loadtest/demo.yml). Open it again with
#   `docker run -v "$PWD/prometheus:/prometheus" prom/prometheus --storage.tsdb.path=/prometheus`.
# - logs.jsonl.gz: every log line of the run's window from Loki, by logcli. Batches of 1,000 lines: an answer of 5,000
#   was 6.3 MB, over Loki's 4 MB message limit (the trial run, 6 Dec).
# - traces/: the traces of the real Buyers' requests (their accounts are not `loadtest_`), and the 20 slowest of the
#   window, each as Tempo's JSON (OTLP), which Tempo or any OTLP receiver takes back.
# Usage: loadtest/export.sh <run folder> <start, Unix seconds> <end, Unix seconds>
set -euo pipefail
folder=$(realpath "$1")
start=$2
end=$3
. "$(dirname "$0")/lib.sh"

rfc() { date -u -d "@$1" +%Y-%m-%dT%H:%M:%SZ; }

echo "== Prometheus: a snapshot"
name=$(curl --fail --silent --show-error -X POST http://127.0.0.1:9090/api/v1/admin/tsdb/snapshot |
  python3 -c 'import json, sys; print(json.load(sys.stdin)["data"]["name"])')
rm -rf "$folder/prometheus"
dc cp "lgtm:/data/prometheus/snapshots/$name" "$folder/prometheus"
dc exec -T lgtm rm -rf "/data/prometheus/snapshots/$name"
du -sh "$folder/prometheus"

echo "== Loki: the window's log lines"
network=$(docker inspect -f '{{range $name, $_ := .NetworkSettings.Networks}}{{$name}}{{end}}' \
  "$(dc ps --quiet lgtm)")
docker run --rm --network "$network" -e LOKI_ADDR=http://lgtm:3100 \
  grafana/logcli:3.7.10@sha256:5cbaeae992f978540c781ffb1a89da3d35a9bcf8b0679fd9d7808c6047ffdc7e \
  query --quiet --forward --limit 0 --batch 1000 --output jsonl --from "$(rfc "$start")" --to "$(rfc "$end")" \
  '{service_name=~".+"}' | gzip >"$folder/logs.jsonl.gz"
echo "$(zcat "$folder/logs.jsonl.gz" | wc -l) lines"

echo "== Tempo: the real Buyers' traces and the 20 slowest"
mkdir -p "$folder/traces"
real=$(dc exec -T postgres psql -U concert -d concert -At -c \
  "SELECT DISTINCT a.id FROM account a JOIN payment p ON p.account_id = a.id
   WHERE p.show_id = md5('loadtest-show-1001')::uuid AND a.clerk_user_id NOT LIKE 'loadtest\_%'" </dev/null)
tempo() { dc exec -T lgtm curl --fail --silent --show-error --get "http://127.0.0.1:3200$1" "${@:2}" </dev/null; }
slowest=$(tempo /api/search --data-urlencode 'q={ kind = server && duration > 200ms }' \
  --data-urlencode "start=$start" --data-urlencode "end=$end" --data-urlencode limit=2000 |
  python3 -c 'import json, sys
traces = json.load(sys.stdin).get("traces", [])
for t in sorted(traces, key=lambda t: -t.get("durationMs", 0))[:20]:
    print(t["traceID"])')
# The real Buyers' trace IDs, from their log lines (an ID of 32 hex digits beside their account ID).
mine=$(zcat "$folder/logs.jsonl.gz" | REAL="$real" python3 -c 'import os, re, sys
accounts = os.environ["REAL"].split()
found = set()
for line in sys.stdin:
    if any(a in line for a in accounts):
        found.update(re.findall(r"trace_id\W+([0-9a-f]{32})", line))
print("\n".join(sorted(found)))')
count=$(printf '%s' "$mine" | grep -c . || true)
echo "real Buyers' traces: $count"
for id in $mine; do tempo "/api/v2/traces/$id" >"$folder/traces/real-$id.json" || echo "trace $id not found"; done
for id in $slowest; do tempo "/api/v2/traces/$id" >"$folder/traces/slow-$id.json" || echo "trace $id not found"; done
echo "traces kept: $(find "$folder/traces" -name '*.json' | wc -l)"
