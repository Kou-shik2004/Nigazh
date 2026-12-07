# Logs, traces and metrics in development

`task up` also starts Grafana's all-in-one image (`grafana/otel-lgtm`, about 800 MB of memory) and one OpenTelemetry
Collector (about 70 MB, capped at 512 MB). The collector reads every container's output from Docker's log files and
takes OTLP from the app. It removes personal attributes, drops the traces of requests the IP limits refused, and sends
everything to Grafana. Production uses the same collector settings with only the exporter changed.

- Open <http://localhost:3000> (user `admin`, password `admin`), then **Explore**. The Loki data source has every
  container's lines (label `service_name`); the Tempo data source has the traces.
- Two dashboards load from `observability/grafana/dashboards/` when Grafana starts. **Overview** shows requests,
  failures and latency by route and by app copy, failed health checks and the error log lines. **Server and stores**
  shows the host, the containers, the database pool, each store's memory against `maxmemory`, evictions, refused writes
  and store errors. Edit the file, not the page: the browser cannot save over them. A panel with no data has had
  nothing to show yet.
- Seven alerts load from `observability/grafana/alerting/concert.yaml` (Alerting, folder `Concert`): Many errors, Store
  down, Kept store full, Kept store filling, Cache store down, Server full and Defences busy. Each links its page in
  [docs/runbooks](../runbooks/). Locally nobody is paged; the state shows in Grafana.
- The app sends its traces and request metrics to the collector (`CONCERT_CORE_OTLP_ENDPOINT` in `.env`; empty turns
  telemetry off). A trace holds the request, its database calls and its store commands (the command name only, never
  its arguments). Metrics are sent every 60 seconds, so a new panel fills after a minute. The standard
  `OTEL_TRACES_SAMPLER` and `OTEL_TRACES_SAMPLER_ARG` decide which traces are kept; with neither set, every trace is
  kept.
- The Grafana stack keeps no volume in development: `task down` followed by `task up` starts it clean.
- The app logs coloured text in development (`CONCERT_CORE_LOG_FORMAT=console`). Set `json` in `.env` to have each line
  parsed and linked to its trace by `trace_id`; staging and production always log JSON.
- The Grafana image is 3.6 GB on disk, so it is in the Compose profile `observability`. `task up` turns the profile on,
  and a plain `docker compose up` (the one CI runs) does not pull it.
