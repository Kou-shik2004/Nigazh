#!/usr/bin/env bash
# What the server needs beside the containers: the database's certificate bundle, the origin certificate, and three
# systemd units. Safe to run again; every deploy runs it.
set -euo pipefail
here=$(cd "$(dirname "$0")" && pwd)

install -d -m 0755 /opt/concert /opt/concert/bin
if [ ! -s /opt/concert/rds-ca.pem ]; then
  curl -fsSL https://truststore.pki.rds.amazonaws.com/global/global-bundle.pem -o /opt/concert/rds-ca.pem
  chmod 0644 /opt/concert/rds-ca.pem
fi

install -m 0755 "$here/render-settings.sh" "$here/renew-certificate.sh" "$here/restart-unhealthy.sh" /opt/concert/bin/
install -m 0644 "$here"/systemd/* /etc/systemd/system/
systemctl daemon-reload
systemctl enable concert-settings.service >/dev/null 2>&1
systemctl enable --now concert-certificate.timer concert-restart-unhealthy.timer >/dev/null 2>&1

# The first deploy gets the certificate; later ones leave it to the timer.
[ -s /opt/concert/tls/fullchain.pem ] || /opt/concert/bin/renew-certificate.sh
