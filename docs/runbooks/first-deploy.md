# The first deploy, in order

This is the order the first production deploy followed. Before it come the load and failure runs, and the launch
checklist's lines that apply.

1. The AWS account, credits and budget ([aws-free-plan-limits.md](aws-free-plan-limits.md)).
2. The domain bought, and each outside service made for production: Clerk (production instance on the domain, its
   webhook at `https://<domain>/api/webhooks/auth-provider`), Razorpay (test mode, its webhook at
   `https://<domain>/api/webhooks/payment-gateway`), Brevo (SMTP key, the
   domain's SPF and DKIM), Turnstile (keys for this hostname only), Grafana Cloud, Sentry.
3. Secrets and settings into the parameter store ([production-secrets.md](production-secrets.md)). Also these, which are not secret:
   `app/CONCERT_ACCOUNTS_CLERK_JWT_KEY`, `app/CONCERT_ACCOUNTS_DEVICE_COOKIE_SIGNING_KEY_ID`,
   `app/CONCERT_BOOKINGS_QR_SIGNING_KEY_ID`, `app/CONCERT_QUEUE_PASS_SIGNING_KEY_ID`,
   `app/CONCERT_NOTIFICATIONS_SMTP_USER`, `app/CONCERT_NOTIFICATIONS_SENDER_NAME`. Every name is in `.env.example`.
4. The AWS resources ([infra/README.md](../../infra/README.md)): the zone first, the registrar's name servers, then the rest. Confirm the SNS
   subscription mail.
5. The database users, once, on the server: unpack the server files of a commit, then
   `sudo compose/production/database-users.sh`.
6. The repository's variables and secrets, the AWS role last, because it switches the deploy on:
   `PRODUCTION_SITE_URL`, `PRODUCTION_CLERK_PUBLISHABLE_KEY`, `PRODUCTION_TURNSTILE_SITE_KEY`, `PRODUCTION_FARO_URL`,
   `VITE_SENTRY_DSN`, `AWS_SERVER_ID`, `AWS_SITE_BUCKET`, `AWS_DISTRIBUTION_ID`, then `AWS_DEPLOY_ROLE_ARN`
   (`tofu -chdir=infra output github_variables`).
7. Push, or re-run `backend` and `frontend` on `main`: the deploy follows when both are green.
8. The seed, on the server in `/opt/concert/current`, dry run first, then `--execute` ([demo-data.md](demo-data.md)).
9. The first deploy's checks: streams through CloudFront, the memory of every process (set `limits.env` from it),
   sign-in on a phone, the scheduled jobs in the logs.
