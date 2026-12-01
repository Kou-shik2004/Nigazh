#!/usr/bin/env bash
# The certificate of origin.<domain>, which CloudFront checks (H7). Port 80 is closed to the world, so Let's Encrypt
# checks a DNS record (certbot's Route 53 plugin, with the server's role). certbot renews only when one is due.
set -euo pipefail

server_value() {
  aws ssm get-parameter --region ap-southeast-2 --name "/concert/production/server/$1" --query Parameter.Value --output text
}
domain=$(server_value DOMAIN)
name=origin.$domain

docker run --rm \
  -v /etc/letsencrypt:/etc/letsencrypt -v /var/lib/letsencrypt:/var/lib/letsencrypt \
  certbot/dns-route53:v5.10.0@sha256:c7bccbc3c8956ec93cebebd95961b1be1489eb30e15a4444f8bc96171bea56e3 \
  certonly --dns-route53 --domain "$name" --cert-name "$name" --keep-until-expiring \
  --non-interactive --agree-tos --register-unsafely-without-email

# Nginx runs as user 101 and reads only its own copy.
install -d -m 0755 /opt/concert/tls
install -m 0400 -o 101 -g 101 "/etc/letsencrypt/live/$name/fullchain.pem" /opt/concert/tls/fullchain.pem.new
install -m 0400 -o 101 -g 101 "/etc/letsencrypt/live/$name/privkey.pem" /opt/concert/tls/privkey.pem.new
mv /opt/concert/tls/fullchain.pem.new /opt/concert/tls/fullchain.pem
mv /opt/concert/tls/privkey.pem.new /opt/concert/tls/privkey.pem

edge=$(docker ps -q --filter label=com.docker.compose.project=concert-production \
  --filter label=com.docker.compose.service=edge)
if [ -n "$edge" ]; then docker exec "$edge" nginx -s reload; fi
