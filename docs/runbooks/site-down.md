# Site down

Critical. Grafana Synthetic Monitoring calls `GET /api/health` through CloudFront every minute from two places, Sydney
and Singapore, and neither got an answer for a minute (`probe_success{job="Site health"}`). The check is "Site health"
in Grafana Cloud's Synthetics.

The CloudWatch alarm `concert-server-status-check` (the server failed an EC2 status check for 2 minutes, or reports
nothing) also leads here.

Commands below use `dc` from [production-data.md](production-data.md).

## What Buyers notice

Everything: the page does not load, or it loads and every call to the API fails with "back soon".

## Check first

1. Synthetics, "Site health": which step failed (DNS, connect, TLS, status code) and from where. A failure from one
   place only does not fire this alert.
2. From any machine:

   ```bash
   curl -sS -o /dev/null -w '%{http_code} %{content_type}\n' https://nigazh.app/api/health
   ```

   A 504 from CloudFront means the server did not answer. A 403 means the server refused CloudFront's secret header
   ([production-secrets.md](production-secrets.md#origin-secret)). A TLS error between CloudFront and the server is the
   origin certificate ([origin-certificate.md](origin-certificate.md)). A DNS error means the Route 53 zone or the
   registrar's name servers.
3. The server: in the EC2 console, the instance's status checks. Then, in a shell on it, `dc ps` and
   `dc logs --tail 100 api`.
4. A deploy in the last half hour: the `deploy` workflow in GitHub Actions.

## Recover

- Containers stopped or unhealthy: `dc up --detach --wait` from `/opt/concert/current`, then watch `/api/health`.
- A deploy broke it: roll back ([rollback.md](rollback.md)).
- The server failed its status check: reboot it from the EC2 console. The database is on RDS, so the server holds
  nothing that a reboot loses except logs not yet sent. The stores start empty, as in [Store down](store-down.md).
- CloudFront's secret header, the origin certificate or DNS: the pages named in step 2.
