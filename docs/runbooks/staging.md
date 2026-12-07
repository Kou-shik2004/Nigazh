# Run staging

Staging is the whole app as it deploys, on a Linux machine with Docker Engine, for the load, stress and failure runs.
It runs the backend image that CI built from one commit, two app copies behind Nginx, and the staging frontend built on
the machine from the same commit. It is a test bench, not a release gate.

## Before the first run

- A clone of the repository at `~/concert-staging`, with an ignored `.env` there that holds test-mode keys only.
- A login to `ghcr.io` that can read packages.
- Besides the values of `.env.example`, that `.env` needs `STAGING_LAN_IP`, `STAGING_GRAFANA_PASSWORD`,
  `STAGING_CSP_REPORT_URI` and `CONCERT_ACCOUNTS_LOAD_TEST_KEY` (`openssl rand -hex 32`; the load test signs its own
  tokens with it). A missing one stops the start and names it.

## Start and stop

Staging's Compose project is `concert-staging`, so its volumes never touch development's, but it uses the same ports.

```sh
task down            # stop the development stack first
task staging         # the newest published commit; `task staging -- <sha>` for another
task staging-down    # stops staging; the volumes are kept
```

When CI has published no image for the commit, build and scan it on the machine and start from that one. Both commands
use the same commit:

```sh
task staging-image
STAGING_IMAGE=concert-api task staging
```

| What | Address |
|---|---|
| The site | <http://localhost:8080> |
| Mailpit | <http://localhost:8025> |
| Grafana, over the LAN | `http://<STAGING_LAN_IP>:3000`, user `admin`, password `STAGING_GRAFANA_PASSWORD` |

Grafana keeps 7 days of logs, traces and metrics. `scripts/check-edge.sh` checks the Nginx settings on the machine. App,
job and Nginx access lines are JSON. Postgres, Redis and Nginx's error log write plain text, which the collector keeps
with the container's name.

## The production image

`task build` builds the image for the current commit (`concert-api:<sha>`). It runs as a non-root user, holds no
development tools or tests, and refuses to build without the commit SHA, which becomes the release on every log line.

## Related

- [loadtest/README.md](../../loadtest/README.md): the load runs.
- [failure-runs.md](failure-runs.md): the failure runs.
