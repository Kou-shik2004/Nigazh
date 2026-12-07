# A process that stops answering its health check is restarted

Status: accepted on 23 Nov 2026 for the job processes; the API joined on 1 Dec 2026, and production's restarter and
the faster API timing came on 1 and 4 Dec 2026.

## Context

A Docker Compose restart policy acts only when a container exits. A worker, the scheduler or an API copy that keeps
running but stops answering is only marked `unhealthy`, and stays stuck (Swarm acts on health; Compose does not).
Open-source Nginx checks its upstreams only passively, so a hung API copy keeps getting requests, each one waiting the
30-second read timeout.

## Decision

Every process that must be restarted when it hangs has a health check and the label `autoheal=true`:

| Process | Health check | Unhealthy after |
|---|---|---|
| `worker`, `worker-critical`, `scheduler` | The process's own ping, every 30 s | 3 misses (about 90 s) |
| `api` | Any HTTP answer from `/api/health`, a 503 included, within 3 s; every 5 s | 2 misses |

The API's check counts only silence, so a copy that answers 503 while it drains or while the database is down is not
restarted.

- In development and staging, the [`willfarrell/autoheal`](https://github.com/willfarrell/docker-autoheal) sidecar,
  pinned by version and digest, restarts every labelled container that turns unhealthy.
- In production, no container may mount the Docker socket, so a systemd timer on the server runs
  [`restart-unhealthy.sh`](../../compose/production/restart-unhealthy.sh) every 5 s.
- The wait before the kill is the container's `autoheal.stop.timeout` label: 1 s for the API, because a frozen
  process can never use a graceful stop, and Docker's 10 s for the job processes.
- A deploy pauses the restarter. On SIGTERM, Uvicorn closes its socket at once, so a draining copy fails its
  checks, and the restarter would restart a container that Compose is stopping. This cut the site for about 20 s once.
  [`deploy.sh`](../../compose/production/deploy.sh) stops the timer first and starts it again when it ends, even on
  failure; staging's script does the same with the sidecar.

In the failure runs, an API copy frozen with SIGSTOP was restarted 16 s after the freeze, and 0.82% of requests failed
while the other copy carried the load ([results](../results.md#failure-runs)).

## Options considered

- Only mark the container unhealthy: nothing would repair a hung process.
- Make the health check kill the process: a signal sent to PID 1 from inside its own container is ignored unless the
  process handles it, so a stuck process stays stuck.
- A process manager inside the container (supervisord, s6): one more thing in the image, and it hides a crash loop
  from Docker's own restart and health view.

## Consequences

- An API copy too busy to answer within 3 s, twice in a row, is restarted. Under the failure runs' load, all 160
  checks passed and the slowest took 260 ms.
- A task that was running when a worker is restarted goes back on the queue after the broker's visibility timeout (5
  minutes), as after a hard kill.
- In development and staging, the sidecar mounts the Docker socket, so anything that can reach it controls every
  container. It listens on no port and acts only on labelled containers. Its image (1.2.0) is from July 2021; the script
  is small and does what is needed.
