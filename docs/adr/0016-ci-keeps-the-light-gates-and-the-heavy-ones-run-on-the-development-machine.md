# CI keeps the light gates; the heavy ones run on the development machine

Status: accepted on 4 Dec 2026. Supersedes [ADR 0008](0008-browser-tests-skip-pushes-that-touch-only-the-backend.md).

## Context

GitHub's free runner for a private repository has two cores. On it, the backend's whole test suite took 16 to 22
minutes (1,247 s on 4 Dec 2026), ZAP's scan about 6 minutes and the browser tests about 6 more, so one push cost close
to half an hour of runner time. The runner's speed also varied by about 1.5 times, and the browser tests crashed on it
more than once, so red runs often named no real bug. The development machine has 16 threads and 32 GB of memory and
runs the same suite in about two minutes.

## Decision

CI keeps only the gates that finish in minutes and need no running services:

- Backend ([`backend.yml`](../../.github/workflows/backend.yml)): every published port is on 127.0.0.1,
  hadolint, the dev image build, ruff, the ruff format check and mypy; on `main`, the image build, its Trivy scan and
  the push.
- Frontend ([`frontend.yml`](../../.github/workflows/frontend.yml)): install and `npm audit`, the API contract
  (oasdiff) and the generated client's drift, lint, the design tokens lint, the format check, types, dead code
  (knip), Vitest, both builds, the bundle budget, gitleaks on the built files and the build checks.
- Security ([`security.yml`](../../.github/workflows/security.yml)): gitleaks over the history, zizmor and
  pip-audit.

`task check` ([`scripts/check.sh`](../../scripts/check.sh)) runs the rest on the development machine: the whole pytest
suite (the migrations up, down and up included), the SIGTERM check of the job processes, the Razorpay live suite,
ZAP's API scan, and the browser tests in Chromium, Firefox and WebKit followed by the visual tests, all in the pinned
Playwright image. The Razorpay live suite moved too, though it takes two minutes: it calls a real outside service, so
a Razorpay outage turned `main` red with no bug in the code.

The deploy waits for the newest backend run and the newest frontend run to be wholly green.

## Options considered

- Keep [ADR 0008](0008-browser-tests-skip-pushes-that-touch-only-the-backend.md): it shortened backend pushes but still
  ran the browser tests on every other push, and the backend suite stayed in CI.
- A self-hosted runner on the development machine: CI would depend on one laptop being on, and a public repository's
  pull requests could run code on it.
- Larger GitHub runners: they need a paid plan.

## Consequences

Nothing in CI stops a publish that skipped `task check`; the rule is kept by habit. A change that breaks a test is
found when `task check` runs, not by its push. The visual baselines are made on the development machine
(`frontend/scripts/visual.sh --update-snapshots`), in the same pinned image that checks them.
