# Server full

Warning. The host's memory is above 90%, or its disk above 75% (writable file systems), for 10 minutes. The same panels are in "Server and stores".

## What Buyers notice

Nothing yet. A host that runs out of memory kills a container (a store or the API); a full disk stops the database writing. Either one turns into "Store down" or "Many errors".

## Check first

1. "Server and stores": "Memory of each container" shows who holds the memory; "Host CPU, memory and disk" shows the trend.
2. Disk: `df -h` on the host, then `docker system df` (images, build cache, container logs) and the size of the database volume.
3. Logs: Docker keeps each container's output in a file; `docker compose logs` size grows until rotated. The collector reads them, so Loki has the copy that matters.

## Recover

- **Disk:** `docker image prune` and `docker builder prune` for old images; rotate or truncate a runaway container log only after Loki has it. Never remove the database volume.
- **Memory:** restart the container that grew (`docker compose restart <service>`); if it is the same one each time, that is a leak to fix, not a restart to repeat.
- A host that is simply too small for the load needs a bigger server (decided in ticket D's sizing, not here).

## Grafana Cloud usage

The alert "Server full (Grafana Cloud)" fires when Grafana Cloud's active series pass 8,000, or its logs or traces pass
40 GB over the last 30 days (the free plan: 10,000 series, 50 GB of each a month; low-level 7). Nothing breaks yet;
past the plan Grafana drops data, and dashboards and alerts go blind.

- Check: Grafana Cloud's "Billing/Usage" dashboard and "Cardinality management - 1 - overview" (which metric or label
  grew).
- Series: a new label with many values (an ID or a path) is the usual cause; drop or bound it in the code or the
  collector (low-level 7, the 10,000-series weakest point).
- Traces: lower the sampling ratio (`OTEL_TRACES_SAMPLER_ARG` in production's settings), then restart the API.
- Logs: a component logging in a loop; fix it, or drop its lines in the collector.

