# Architecture decision records

Each file here records one decision that shaped Nigazh: the problem, what was chosen, the options that were not, and
what the choice costs. [DESIGN.md](../../DESIGN.md) explains how the system works; these records explain why parts of
it are built the way they are.

## Format

Every record follows [Michael Nygard's format](https://cognitect.com/blog/2011/11/15/documenting-architecture-decisions)
with the options section of [MADR](https://adr.github.io/madr/):

- A title that states the decision.
- A status line: accepted, or superseded by a later record, with dates.
- Context: the problem and the forces behind it.
- Decision: what was chosen and how it works.
- Options considered: each other option, and why it was not taken.
- Consequences: the cost, and what would make the decision worth revisiting.

A record that is replaced is kept, marked as superseded, and links the record that replaced it. A new decision gets the
next number; numbers are never reused.

## Records

| ADR | Decision | Status |
|---|---|---|
| [0001](0001-folder-layout-by-domain.md) | The backend is laid out by domain, nine areas, writes only through the owning area | Accepted, 19 Nov 2026 |
| [0002](0002-seat-map-on-canvas.md) | The seat map is drawn on one canvas, with a focus button as its keyboard and screen-reader path | Accepted, 19 Nov 2026 |
| [0003](0003-sign-in-by-clerk-with-our-own-account-table.md) | Sign-in runs on Clerk; our own account table holds roles, suspension and ownership | Accepted, 19 Nov 2026 |
| [0004](0004-component-page-is-a-code-route-in-development-builds-only.md) | The component page is a code route added only in development builds | Accepted, 22 Nov 2026 |
| [0005](0005-three-self-hosted-fonts-with-measured-fallbacks.md) | Three self-hosted fonts, each with a measured fallback face, and no rupee sign in any of them | Accepted, 22 Nov 2026 |
| [0006](0006-the-api-client-generator-runs-from-its-own-package.md) | The API client generator runs from its own package, with TypeScript 6 | Accepted, 22 Nov 2026 |
| [0007](0007-error-codes-are-listed-by-hand-in-the-frontend.md) | The frontend lists the API's error codes by hand | Accepted, 22 Nov 2026 |
| [0008](0008-browser-tests-skip-pushes-that-touch-only-the-backend.md) | The browser tests skip a push that touches only the backend | Superseded by 0016, 4 Dec 2026 |
| [0009](0009-an-autoheal-sidecar-restarts-a-job-process-that-stops-answering.md) | A process that stops answering its health check is restarted | Accepted, 23 Nov 2026; changed 4 Dec 2026 |
| [0010](0010-the-razorpay-breaker-is-pybreaker-with-our-own-storage-and-trial-gate.md) | The Razorpay breaker is pybreaker with our own storage, `calling()` and a trial gate | Accepted, 24 Nov 2026; changed 6 Dec 2026 |
| [0011](0011-seaweedfs-stands-in-for-s3-in-development-and-ci.md) | SeaweedFS stands in for S3 in development and CI | Accepted, 28 Nov 2026 |
| [0012](0012-live-streams-are-fed-by-one-pending-map-and-one-subscriber-per-copy.md) | Live streams are fed by a pending map and one subscriber per app copy | Accepted, 28 Nov 2026 |
| [0013](0013-the-inside-set-decides-whether-a-queue-pass-holds.md) | The set of Buyers inside decides whether a queue pass holds | Accepted, 28 Nov 2026 |
| [0014](0014-the-load-test-signs-its-own-tokens-on-staging.md) | The load test signs its own tokens on staging | Accepted, 29 Nov 2026 |
| [0015](0015-opentofu-describes-the-aws-side.md) | OpenTofu describes the AWS side of production | Accepted, 1 Dec 2026 |
| [0016](0016-ci-keeps-the-light-gates-and-the-heavy-ones-run-on-the-development-machine.md) | CI keeps the light gates; the heavy ones run on the development machine | Accepted, 4 Dec 2026 |
| [0017](0017-the-database-sleeps-when-nobody-uses-the-site.md) | The database sleeps when nobody uses the site, and the first visit wakes it | Accepted, 14 Dec 2026 |
