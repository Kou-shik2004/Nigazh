# Runbooks

How Nigazh's production is run: what to do when an alert fires, and the steps for routine work such as rotating a key,
rolling back or restoring the database. [DESIGN.md](../../DESIGN.md) explains how the system works and how it fails;
these pages say what to do about it.

Production runs on one AWS server with Docker Compose, an RDS database and CloudFront in front. Every command on the
server uses two shell functions, `dc` and `kept`, defined in [A shell on the server](production-data.md). Start there
if you have not opened a shell before.

## How the pages are written

Each alert has one page, named after the alert. The shape follows the per-alert runbooks of
[prometheus-operator](https://runbooks.prometheus-operator.dev/) and the playbooks in Google's
[SRE workbook](https://sre.google/workbook/on-call/):

- An opening line: the severity, what fires the alert in plain words, and its metric.
- What Buyers notice: the impact, so you know how fast to act.
- Check first: numbered checks, the most likely cause first.
- Recover: what to do for each cause, and when the alert clears.

A procedure (a rotation, a rollback, a restore) says when to use it, what you need before you start, the numbered
steps, and how to check it worked. Records (the incident log, the failure runs) keep their own shape.

## Alerts

The Grafana rules are in [`observability/grafana/alerting/concert.yaml`](../../observability/grafana/alerting/concert.yaml)
and [`observability/grafana/cloud/alerts.yaml`](../../observability/grafana/cloud/alerts.yaml); each carries a
`runbook_url` to its page here. They run on staging's Grafana today. Production's Grafana Cloud does not hold them yet:
[`infra/grafana/`](../../infra/grafana/) adds them, and that step is still open. The AWS alarms are in
[`infra/alerts.tf`](../../infra/alerts.tf) and email through SNS.

| Alert | Severity | Defined in | Runbook |
|---|---|---|---|
| Site down | Critical | Grafana Cloud (Synthetic Monitoring) | [site-down.md](site-down.md) |
| Many errors | Critical | Grafana | [many-errors.md](many-errors.md) |
| Store down | Critical | Grafana | [store-down.md](store-down.md) |
| Kept store full | Critical | Grafana | [kept-store-full.md](kept-store-full.md) |
| Payments stuck | Critical | Grafana | [payments-stuck.md](payments-stuck.md) |
| Payments paused | Critical | Grafana | [payments-paused.md](payments-paused.md) |
| Pages slow | Critical | Grafana | [slow-requests.md](slow-requests.md#pages) |
| Holding a Seat slow | Critical | Grafana | [slow-requests.md](slow-requests.md#holding-a-seat) |
| Joining the queue slow | Critical | Grafana | [slow-requests.md](slow-requests.md#joining-the-queue) |
| Paying slow | Critical | Grafana | [slow-requests.md](slow-requests.md#paying) |
| Kept store filling | Warning | Grafana | [kept-store-filling.md](kept-store-filling.md) |
| Cache store down | Warning | Grafana | [cache-store-down.md](cache-store-down.md) |
| Server full | Warning | Grafana | [server-full.md](server-full.md) |
| Server full (Grafana Cloud) | Warning | Grafana Cloud | [server-full.md](server-full.md#grafana-cloud-usage) |
| Defences busy | Warning | Grafana | [defences-busy.md](defences-busy.md) |
| Background work late | Warning | Grafana | [background-work-late.md](background-work-late.md) |
| Emails piling up | Warning | Grafana | [emails-piling-up.md](emails-piling-up.md) |
| Money and tickets disagree | Warning | Grafana | [money-and-tickets-disagree.md](money-and-tickets-disagree.md) |
| Refunds need the Admin | Warning | Grafana | [refunds-need-the-admin.md](refunds-need-the-admin.md) |
| Pages slowly over target | Warning | Grafana | [slow-requests.md](slow-requests.md#pages) |
| Holding a Seat slowly over target | Warning | Grafana | [slow-requests.md](slow-requests.md#holding-a-seat) |
| Joining the queue slowly over target | Warning | Grafana | [slow-requests.md](slow-requests.md#joining-the-queue) |
| Paying slowly over target | Warning | Grafana | [slow-requests.md](slow-requests.md#paying) |
| `concert-server-status-check` | Email | CloudWatch alarm | [site-down.md](site-down.md) |
| `concert-database-cpu` | Email | CloudWatch alarm | [database-busy-or-full.md](database-busy-or-full.md) |
| `concert-database-storage` | Email | CloudWatch alarm | [database-busy-or-full.md](database-busy-or-full.md) |
| `concert-database-memory` | Email | CloudWatch alarm | [database-busy-or-full.md](database-busy-or-full.md) |
| RDS backup or failure event | Email | EventBridge rule | [database-backup-failed.md](database-backup-failed.md) |
| Origin certificate renewal failed | Email | The server's certificate timer | [origin-certificate.md](origin-certificate.md) |

## Secrets and key rotation

| Page | Use it to |
|---|---|
| [production-secrets.md](production-secrets.md) | Find where each secret lives and how each is changed |
| [rotate-razorpay-webhook-secret.md](rotate-razorpay-webhook-secret.md) | Change Razorpay's webhook secret with no lost events |
| [rotate-qr-key.md](rotate-qr-key.md) | Rotate the key that signs ticket QR codes |
| [rotate-device-cookie-key.md](rotate-device-cookie-key.md) | Rotate the key that signs the device cookie |
| [rotate-queue-pass-key.md](rotate-queue-pass-key.md) | Rotate the key that signs the queue pass |

## Deploy, rollback and restore

| Page | Use it to |
|---|---|
| [first-deploy.md](first-deploy.md) | Follow the first production deploy, in order |
| [rollback.md](rollback.md) | Go back to the previous backend or page |
| [sleeping-database.md](sleeping-database.md) | Know what a deploy does when the database is asleep, and wake it by hand |
| [database-restore.md](database-restore.md) | Restore the database to a point in time, and run the drill |
| [store-upgrade.md](store-upgrade.md) | Upgrade or restart an in-memory store safely |
| [production-data.md](production-data.md) | Open a shell on the server and read production data |
| [razorpay-webhook-replay.md](razorpay-webhook-replay.md) | Replay a Razorpay event that was not delivered |
| [clerk-webhook-replay.md](clerk-webhook-replay.md) | Replay a Clerk event that was not delivered |

## Accounts and demo data

| Page | Use it to |
|---|---|
| [admin-account.md](admin-account.md) | Make the one Admin account, and protect it |
| [demo-data.md](demo-data.md) | Seed the made-up Shows and the demo logins, and free the demo Buyer |

## Set-up for a local run and staging

| Page | Use it to |
|---|---|
| [clerk-setup.md](clerk-setup.md) | Set up a Clerk instance and its keys |
| [razorpay-test-mode.md](razorpay-test-mode.md) | Pay with Razorpay's test mode, and receive its webhook locally |
| [staging.md](staging.md) | Run staging, the whole app as it deploys, for load and failure runs |

## Records

| Page | What it holds |
|---|---|
| [incident-log.md](incident-log.md) | One line per incident that Buyers felt |
| [postmortem-template.md](postmortem-template.md) | The template for a longer write-up |
| [failure-runs.md](failure-runs.md) | How each part was broken under load, what happened, and the findings |
| [aws-free-plan-limits.md](aws-free-plan-limits.md) | The AWS free plan's limits that affect production, and its end date |
