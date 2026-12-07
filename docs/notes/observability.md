# Logs, traces and metrics in development

`task up` also starts Grafana's all-in-one image (`grafana/otel-lgtm`) and one OpenTelemetry Collector (capped at
512 MB of memory). The collector reads every container's output from Docker's log files and
takes OTLP from the app. It removes personal attributes, drops the traces of requests the IP limits refused, and sends
everything to Grafana. Production uses the same collector settings with only the exporter changed.

- Open <http://localhost:3000> (user `admin`, password `admin`), then Explore. The Loki data source has every
  container's lines (label `service_name`); the Tempo data source has the traces.
- Five dashboards load from `observability/grafana/dashboards/` when Grafana starts:

  | Dashboard | Shows |
  |---|---|
  | Overview | Requests, failures and latency by route and by app copy, failed health checks, the error log lines |
  | Server and stores | The host, the containers, the database pool, each store's memory against `maxmemory`, evictions, refused writes, store errors, Razorpay's breaker |
  | The sale | Each queued Show's waiting and inside counts, Reservations by result, payments by status, Seats booked, the live streams, and the load test's numbers during a run |
  | Jobs | Each queue's length and oldest task, the workers that answer, each task's outcomes, each finder's last run, emails against the daily cap |
  | Browser | Web Vitals per page, browser errors and slow API calls, from Grafana Faro (development and staging only) |

  Edit the file, not the page: the browser cannot save over them. A panel with no data has had nothing to show yet.
- The 21 alert rules load from `observability/grafana/alerting/concert.yaml` (Alerting, folder `Concert`). Each links
  its page in the [runbooks](../runbooks/README.md), which list them all. Locally nobody is paged; the state shows in Grafana.
- The app sends its traces and request metrics to the collector (`CONCERT_CORE_OTLP_ENDPOINT` in `.env`; empty turns
  telemetry off). A trace holds the request, its database calls and its store commands (the command name only, never
  its arguments). Metrics are sent every 60 seconds, so a new panel fills after a minute. The standard
  `OTEL_TRACES_SAMPLER` and `OTEL_TRACES_SAMPLER_ARG` decide which traces are kept; with neither set, every trace is
  kept.
- The Grafana stack keeps no volume in development: `task down` followed by `task up` starts it clean.
- The app logs coloured text in development (`CONCERT_CORE_LOG_FORMAT=console`). Set `json` in `.env` to have each line
  parsed and linked to its trace by `trace_id`; staging and production always log JSON.
- The Grafana image is about 3.8 GB on disk (`grafana/otel-lgtm:0.41.1`), so it is in the Compose profile `observability`. `task up` turns the profile on,
  and a plain `docker compose up` (the one CI runs) does not pull it.
