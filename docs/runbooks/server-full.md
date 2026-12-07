# Server full

Warning. The server's memory has been above 90%, or its disk above 75% (writable file systems), for 10 minutes. The
server is one `t4g.small` with a 20 GB disk; the database is not on it (RDS). The same numbers are in
"Server and stores".

The second alert on this page, "Server full (Grafana Cloud)", is about Grafana Cloud's free plan: see
[Grafana Cloud usage](#grafana-cloud-usage).

Commands below use `dc` from [production-data.md](production-data.md).

## What Buyers notice

Nothing yet. A server that runs out of memory kills a container (a store or an app copy), which turns into
[Store down](store-down.md) or [Many errors](many-errors.md). A full disk stops new images and logs.

## Check first

1. "Server and stores": "Memory of each container" shows who holds the memory; "Host CPU, memory and disk" shows the
   trend.
2. Disk, on the server: `df -h`, then `docker system df` (images, build cache, containers).
3. Container logs are capped by Compose (`json-file`, 3 files of 10 MB each per container), and the collector sends
   them to Grafana Cloud, so they are rarely the cause.

## Recover

- Disk: `docker image prune` removes images no container uses; the deploy keeps the release before the live one
  for a rollback, and its image comes back with `dc pull` if needed. `docker builder prune` removes build cache.
- Memory: restart the container that grew (`dc restart <service>`). If the same one grows every time, that is a leak
  to fix in the code, not a restart to repeat.
- A server too small for the load needs a bigger instance type in `infra/server.tf`. The load runs measured what one
  server holds ([results](../results.md)).

## Grafana Cloud usage

The alert "Server full (Grafana Cloud)" fires when Grafana Cloud's active series pass 8,000, or its logs or traces pass
40 GB over the last 30 days. The free plan holds 10,000 series and 50 GB of each a month. Nothing breaks yet; past the
plan Grafana drops data, and dashboards and alerts go blind.

- Check: Grafana Cloud's "Billing/Usage" dashboard, and "Cardinality management - 1 - overview" for the metric or label
  that grew.
- Series: a new label with many values (an ID or a path) is the usual cause. Drop or bound it in the code or the
  collector.
- Traces: production keeps every trace while no sampler is set. Set `app/OTEL_TRACES_SAMPLER` to
  `parentbased_traceidratio` and `app/OTEL_TRACES_SAMPLER_ARG` to the share to keep (for example `0.1`) with
  `compose/production/put-setting.sh`, then deploy ([production-secrets.md](production-secrets.md)).
- Logs: a component logging in a loop. Fix it, or drop its lines in the collector.
