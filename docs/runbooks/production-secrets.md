# Production secrets: where they are and how each is changed

Every secret is in AWS's Systems Manager Parameter Store, as an encrypted `SecureString` under
`/concert/production/`. The server reads them into memory when it starts and at every deploy
(`compose/production/render-settings.sh`); none is written to its disk. Put one with
`compose/production/put-setting.sh <group>/<NAME>` after `aws login`.

A changed value reaches the app at the next deploy: run the `deploy` workflow by hand with both rollback fields empty.
A value only the stores read needs a store restart ([store-upgrade.md](store-upgrade.md)).

## The list

| Parameter (under `/concert/production/`) | What it is | How to change it |
|---|---|---|
| `app/CONCERT_CORE_DATABASE_PASSWORD` | The app's database user | [Database users](#database-users) |
| `migrate/CONCERT_MIGRATION_DATABASE_PASSWORD` | The migration user | [Database users](#database-users) |
| `server/DATABASE_READONLY_PASSWORD` | The read-only user | [Database users](#database-users) |
| `server/DATABASE_MASTER_PASSWORD` | RDS's master user | [Database master](#database-master) |
| `app/CONCERT_CORE_STORE_PASSWORD`, `app/CONCERT_CORE_CACHE_PASSWORD` | The two in-memory stores | [Store passwords](#store-passwords) |
| `app/CONCERT_ACCOUNTS_CLERK_SECRET_KEY` | Clerk's backend key | [A key made in a dashboard](#a-key-made-in-a-dashboard) |
| `app/CONCERT_ACCOUNTS_CLERK_WEBHOOK_SECRET` | Clerk's webhook signing secret | [A key made in a dashboard](#a-key-made-in-a-dashboard) |
| `app/CONCERT_PAYMENTS_RAZORPAY_KEY_ID`, `..._KEY_SECRET` | Razorpay's API key (test mode) | [A key made in a dashboard](#a-key-made-in-a-dashboard) |
| `app/CONCERT_PAYMENTS_RAZORPAY_WEBHOOK_SECRET` | Razorpay's webhook secret | [rotate-razorpay-webhook-secret.md](rotate-razorpay-webhook-secret.md) |
| `app/CONCERT_NOTIFICATIONS_SMTP_PASSWORD` | Brevo's SMTP key | [A key made in a dashboard](#a-key-made-in-a-dashboard) |
| `app/CONCERT_QUEUE_TURNSTILE_SECRET_KEY` | Turnstile's secret key | [A key made in a dashboard](#a-key-made-in-a-dashboard) |
| `app/CONCERT_BOOKINGS_QR_KEYS` | Signs ticket QR values, by key ID | [rotate-qr-key.md](rotate-qr-key.md) |
| `app/CONCERT_ACCOUNTS_DEVICE_COOKIE_KEYS` | Signs the device cookie, by key ID | [rotate-device-cookie-key.md](rotate-device-cookie-key.md) |
| `app/CONCERT_QUEUE_PASS_KEYS` | Signs the queue pass, by key ID | [rotate-queue-pass-key.md](rotate-queue-pass-key.md) |
| `app/CONCERT_CORE_SENTRY_DSN` | Where errors go | [A key made in a dashboard](#a-key-made-in-a-dashboard) |
| `edge/ORIGIN_VERIFY_SECRET` | The header CloudFront sends the server | [Origin secret](#origin-secret) |
| `server/GRAFANA_OTLP_ENDPOINT`, `server/GRAFANA_OTLP_AUTHORIZATION` | Where telemetry goes, and its token | [A key made in a dashboard](#a-key-made-in-a-dashboard) |
| `server/GHCR_READ_TOKEN` | Pulls the private image; its package keeps its own visibility, so the token stays needed after the repository went public | [A key made in a dashboard](#a-key-made-in-a-dashboard) |

Settings that are not secret are in the same store: those `infra/settings.tf` writes, and the ones of the first deploy
([first-deploy.md](first-deploy.md)).

The load test's key (`CONCERT_ACCOUNTS_LOAD_TEST_KEY`) is staging's only; production refuses to start with it.

## A key made in a dashboard

1. Make a second key in the service's dashboard, leaving the old one valid.
2. Put it: `compose/production/put-setting.sh <group>/<NAME>`.
3. Deploy, and check the feature that uses it.
4. Revoke the old key in the dashboard.

Where a service allows only one value (a webhook secret), the calls between steps 1 and 3 are refused and the service
sends them again. If the value leaked, revoke first and accept the gap.

## Database users

1. Make the value: `openssl rand -hex 24`.
2. On the server ([production-data.md](production-data.md) says how to get a shell), as the master user:
   `ALTER ROLE <user> PASSWORD '<value>';`
3. Put it with `put-setting.sh`, then deploy at once: between steps 2 and 3 new connections of that user are refused.

## Database master

1. Put the new value: `compose/production/put-setting.sh server/DATABASE_MASTER_PASSWORD --generate`.
2. Raise `db_master_password_version` in `infra/production.tfvars` and apply ([infra/README.md](../../infra/README.md)).

The app never uses it, so nothing is restarted.

## Store passwords

A store reads its password only when it starts, and a restart loses every Reservation and queue place. Do this only
when no sale is open ([store-upgrade.md](store-upgrade.md)): put the value, run its steps, which recreate the store, then deploy.

## Origin secret

CloudFront and the server must never disagree, so the server accepts both values for a while.

1. Copy the current value to `edge/ORIGIN_VERIFY_PREVIOUS_SECRET`.
2. `put-setting.sh edge/ORIGIN_VERIFY_SECRET --generate`.
3. Deploy: the server now accepts both.
4. `tofu apply` ([infra/README.md](../../infra/README.md)): CloudFront sends the new value. Wait until the distribution says Deployed.
5. Delete the previous parameter and deploy again.
