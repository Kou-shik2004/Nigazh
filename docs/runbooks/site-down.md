# Site down

Critical. Grafana Synthetic Monitoring calls `GET /api/health` through CloudFront every minute from two places, and
neither got an answer twice in a row (low-level 7). The check is "Site health" in Grafana Cloud's Synthetics.

## What Buyers notice

Everything: the page does not load, or it loads and every call to the API fails with "back soon".

## Check first

1. Synthetics, "Site health": which step failed (DNS, connect, TLS, status code) and from where. A failure from one
   place only does not fire this alert.
2. From any machine: `curl -sS -o /dev/null -w '%{http_code} %{content_type}\n' https://nigazh.app/api/health`. A 504
   from CloudFront means the origin did not answer; a 403 means the origin lock refused CloudFront's header
   (`production-secrets.md`, Origin secret); a TLS error between CloudFront and the origin is `origin-certificate.md`;
   a DNS error means the zone or the registrar.
3. The server: in the AWS console, EC2, the instance's status checks; then over SSM, `docker compose ps` in
   `/opt/concert` and the API's last log lines (`docker compose logs --tail 100 api`).
4. A deploy in the last half hour: GitHub, Nigazh, Actions, `deploy`. A deploy that broke it is rolled back
   (`rollback.md`).

## Recover

- Containers stopped or unhealthy: `docker compose up -d` from `/opt/concert`, then watch `/api/health`.
- The server itself failed its status check: reboot it from the EC2 console (the database is RDS; nothing on the host
  is lost but logs not yet sent).
- CloudFront, its origin secret, the origin certificate or DNS: the runbooks named above and the AWS console.
