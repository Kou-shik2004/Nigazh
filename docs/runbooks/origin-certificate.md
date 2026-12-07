# The origin certificate was not renewed

You got the email "Origin certificate renewal failed", or a deploy stopped at its certificate check. This is the
certificate of `origin.<domain>`, which CloudFront checks when it connects to the server. Let's Encrypt certificates
last 90 days and certbot renews 30 days early, so there is time. The deploy refuses to go on when fewer than 21 days
are left.

The certificate of the site itself is AWS's (ACM) and renews by itself while its DNS record stays.

## What Buyers notice

Nothing until the certificate ends. Then every API call fails, because CloudFront refuses to connect to the server.

## Check first

1. A shell on the server ([production-data.md](production-data.md)), then `journalctl -u concert-certificate --since -2d`.
2. Days left: `openssl x509 -in /opt/concert/tls/fullchain.pem -noout -enddate`.
3. The usual causes:
   - Route 53 refused the change: the server's role allows only the TXT record `_acme-challenge.origin.<domain>`
     (`infra/server.tf`), so the domain must match.
   - The DNS check timed out: the registrar's name servers no longer point at the zone.
   - Let's Encrypt's rate limit: wait the time it names.

## Recover

1. Fix the cause above.
2. Renew by hand: `/opt/concert/bin/renew-certificate.sh` (as root).
3. Check the new end date (step 2 above), then run the deploy again if it stopped.
