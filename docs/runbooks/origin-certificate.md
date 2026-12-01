# The origin certificate was not renewed

You got "Origin certificate renewal failed", or a deploy stopped at its certificate check. This is the certificate of
`origin.<domain>`, which CloudFront checks; when it ends, every API call fails. Let's Encrypt certificates last 90 days
and certbot renews 30 days early, so there is time.

1. A shell on the server (`production-data.md`), then `journalctl -u concert-certificate --since -2d`.
2. Run it by hand: `sudo /opt/concert/bin/renew-certificate.sh`.
3. Usual causes:
   - Route 53 refused the change: the server's role allows only the TXT record `_acme-challenge.origin.<domain>`
     (`infra/server.tf`). The domain must match.
   - The DNS check timed out: the registrar's name servers no longer point at the zone.
   - Let's Encrypt's rate limit: wait the time it names.
4. Check the days left: `sudo openssl x509 -in /opt/concert/tls/fullchain.pem -noout -enddate`.

The certificate of the site itself is AWS's (ACM) and renews by itself while its DNS record stays.
