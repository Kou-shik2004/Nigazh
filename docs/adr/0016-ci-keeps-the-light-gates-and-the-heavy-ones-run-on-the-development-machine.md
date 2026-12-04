# CI keeps the light gates; the heavy ones run on the development machine

Replaces ADR 0008.

GitHub's free runner for a private repository has two cores. On it the backend's whole test suite took 16 to 22 minutes
(1,247 s on 4 Dec), ZAP's scan about 6 minutes, and the browser tests about 6 more, so one push cost close to half an
hour of runner time. The runner's speed also varies by about 1.5 times, and the browser tests crashed on it more than
once, so red runs often named no real bug (a flaky search test on 4 Dec). The development machine has 16 threads and
32 GB, and runs the same suite in about two minutes.

## Decision

CI keeps only the gates that finish in minutes and need no running services:

- **backend:** the 127.0.0.1 port check, hadolint, the dev image build, ruff, the ruff format check and mypy; on `main`,
  the image build, its Trivy scan and the push.
- **frontend:** install and `npm audit`, the API contract (oasdiff) and the generated client's drift, lint, the design
  tokens lint, the format check, types, dead code (knip), Vitest, both builds, the bundle budget, gitleaks on the built
  files and the build checks.
- **security:** gitleaks over the history, zizmor and pip-audit, unchanged.

`task check` (`scripts/check.sh`) runs the rest on the development machine, in the testing stage and before every
publish after it (during development a publish has the type check and these light gates; Koushik, 4 Dec): the whole pytest
suite (the migrations up, down and up included), the SIGTERM check of the job processes, the Razorpay live suite, ZAP's
API scan, and the browser tests in Chromium, Firefox and WebKit followed by the visual tests, all three browsers in the
pinned Playwright image. The deploy gate waits for the newest backend run and the newest frontend run to be wholly
green; both hold only light jobs now.

The Razorpay live suite moves too, though it takes two minutes: it calls a real outside service, so a Razorpay outage
turned `main` red with no bug in the code.

## Options not taken

- **Keep ADR 0008 (browser tests skip backend-only pushes):** it shortened backend pushes but still ran the browser
  tests on every other push, and the backend suite stayed in CI.
- **A self-hosted runner on the development machine:** CI would then depend on one laptop being on, and a public
  repository's pull requests could run code on it.
- **Larger GitHub runners:** they need a paid plan.

## Cost

Nothing stops a publish that skipped `task check`: the rule is kept by habit (`git.md`), not by CI. A change made during
development that breaks a test is found in the testing stage, not by its push. The visual baselines are made on the development machine
(`frontend/scripts/visual.sh --update-snapshots`), in the same pinned image that checks them.
