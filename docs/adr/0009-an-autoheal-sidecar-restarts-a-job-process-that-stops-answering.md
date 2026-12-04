# An autoheal sidecar restarts a job process that stops answering

3.14 says the worker container's health check is the ping, "so the host restarts a stuck worker". In plain Docker Compose that
is not true: a restart policy acts only when a container **exits** (Docker's `restart` reference says "on container
termination"), so a worker or scheduler that stays running but stops answering is only marked `unhealthy` and stays stuck
(Swarm acts on health; Compose does not). Production runs Compose with `restart: unless-stopped` (3.25, D40), so the 08-01
line "the container is restarted when it stops answering its ping" needs a mechanism of its own.

## Decision

A small sidecar, `willfarrell/autoheal` (MIT; its README calls itself "a stand-in till there is native support"), watches the
Docker API and restarts every container that is `unhealthy` **and** carries the label `autoheal=true`. The label is on the
`worker`, `worker-critical` and `scheduler` services only. Each job process has the ping as its health check, every 30 s, and
turns unhealthy after three misses in a row (about 90 s), so a worker busy for a moment is never restarted.

The image is pinned by its version and digest (`1.2.0@sha256:...`, standard 12). The restart is a plain Docker restart with a 10 s
wait before the kill, the sidecar's default. A task that was running goes back on the queue after the broker's visibility timeout
(the broker never got its acknowledgement), the same repair as for a hard kill.

## The API too (17-14, 1 Dec)

The failure runs (`docs/runbooks/failure-runs.md`, F2) showed a hung API copy keeps getting requests: open-source Nginx
has only passive checks, so every request sent to it waits the 30 s read timeout, for as long as it hangs. The API is
now labelled too. The reason it was left out (a restart would cut the 503 "draining" of a deploy, and a database outage
answers 503 as well) is met by its check instead: any HTTP answer, a 503 included, is alive, and only silence past 3 s
counts. The check runs every 5 s and turns unhealthy after two misses in a row; while the copy restarts, Nginx's
connects are refused and go to the other copy at once. The cost: a copy too busy to answer the health route within 3 s,
twice in a row, is restarted.

Measured (2 Dec, staging, `docs/runbooks/failure-runs.md` F2): with the load of the failure runs every check of both copies
passed (160 checks, slowest 260 ms), so a busy copy is not restarted. `docker pause` is restarted in the same second,
because Docker marks a paused container `unhealthy` by itself (moby #46203); the 15 s timing for a frozen process is
not yet shown by a run.

**The frozen-process run (4 Dec, `20261204T115332Z-failures-app-freeze`).** The copy's process was stopped with SIGSTOP
from the host, so only its check could find it. With three misses it was marked unhealthy 23 s after the freeze, and
the restart then waited Docker's 10 s stop time, which a stopped process can never use: 34 s in all, while Nginx kept
sending it about half the requests (each ended in a 504 or a 502). So the API's check now turns unhealthy after **two**
misses, and the restart of an unhealthy API copy kills it after **1 s** (the label `autoheal.stop.timeout: "1"`, which
the sidecar reads; the workers keep 10 s). A deploy's stop is not changed: it uses `stop_grace_period` (40 s), so a
draining copy still finishes its requests. Production's timer looks every **5 s**, not 30 (Koushik, 4 Dec).
The rerun (image `7eff918`, `20261204T122106Z-failures-app-freeze`): unhealthy 15 s after the freeze, restarted at 16 s,
no 504, failed requests 3.28% -> 0.82%. The rest were the other copy's: it carried the whole load alone while the new
copy started (a sizing question, ticket 17-11).

## Production (18-04, 1 Dec)

Production uses no sidecar: low-level 10 H9 lets no production container mount the Docker socket. A systemd timer on the
server restarts the unhealthy containers that carry the label, every 5 s (every 30 s until 4 Dec), each with the wait of
its `autoheal.stop.timeout` label or Docker's 10 s (`compose/production/restart-unhealthy.sh`). The unit logs at
`notice`, so the timer's own start and finish lines stay out of the journal and the restart lines stay in.
Development and staging keep the sidecar.

## The restarter waits out a deploy (4 Dec)

The first deploy after the faster check (`4305f30`) failed, and the second one cut the site for about 20 s (502 and
504 from 12:44:05 to 12:44:21 UTC). On SIGTERM Uvicorn closes its listening socket at once, so a draining old copy fails
every new check: two misses later it was `unhealthy`, and the restarter ran `docker restart` on the container Compose
was stopping (the server's events: `unhealthy api-1`, `kill`, `start api-1`, then Compose's `kill` again). With three
misses every 10 s this had not happened, so the earlier deploys passed. A deploy now stops the timer before it
recreates anything and starts it again when it ends, also when it fails (`compose/production/deploy.sh`); `up --wait`
returns only once the old copies are gone and the new ones are healthy. Staging's script stops the sidecar the same
way (`scripts/staging.sh`). Arcane's auto-heal job does the same: it skips any container whose Compose project is being
updated, because "a restart would race it" (`getarcaneapp/arcane`, `backend/internal/scheduler/auto_heal_job.go`).
The sentence above, "a deploy's stop is not changed", held only once the restarter waits.

## Options not taken

- **Leave it to the deploy ticket (18-07) and only mark the container unhealthy now.** The 08-01 line could not be shown to work,
  and the group's app run could not prove the repair.
- **Make the health check kill the process itself** (the check sends a signal to PID 1). A signal sent to PID 1 from inside its
  own container is ignored unless the process handles it, so a stuck process stays stuck.
- **A process manager inside the container** (supervisord, s6): it would be PID 1 and pass signals on, but it is one more thing
  in the image, and it hides a crash loop from Docker's own restart and health view.

## Cost

- **The sidecar mounts the Docker socket.** Anything that can talk to it can start, stop and restart every container of the host.
  A read-only mount does not narrow it (the socket still answers every call). It is accepted because the sidecar's only input is
  the local socket (it listens on no port), it restarts only labelled containers, and the development stack's collector already
  mounts the same socket (low-level 7). Production's restarter is decided again with the deploy (ticket 18-07).
- **The image is old.** Version 1.2.0 is from July 2021, on Alpine 3.14. The project's last code change is September 2025, and its
  `latest` tag was rebuilt only on the day this was written, which is newer than the week the supply-chain rule asks for. The
  script is small, has what is needed (the label filter, the interval, a stop time per container) and runs on both CPU types.
  The pin is revisited when the deploy ticket picks the production restarter.
- **A restart of an unhealthy worker costs the visibility timeout** (5 minutes) for any task it was running, as a hard kill does.
