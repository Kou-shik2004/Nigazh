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

# Two GB of swap on the disk. The 1.8 GB server has none, and every Python container needs about 190 MB for a few
# seconds at start-up: with all nine starting together the kernel killed them (2 Dec). Swap takes the peak; it is not
# for steady use, so the kernel is told to swap little. A free-plan account cannot resize the server.
if ! swapon --show=NAME --noheadings | grep -q '^/swapfile$'; then
  [ -f /swapfile ] || { fallocate -l 2G /swapfile && chmod 0600 /swapfile && mkswap /swapfile >/dev/null; }
  swapon /swapfile
fi
grep -q '^/swapfile ' /etc/fstab || echo '/swapfile none swap sw 0 0' >>/etc/fstab
printf 'vm.swappiness=10\n' >/etc/sysctl.d/99-concert-swap.conf
sysctl -q -p /etc/sysctl.d/99-concert-swap.conf

install -m 0755 "$here/render-settings.sh" "$here/renew-certificate.sh" "$here/restart-unhealthy.sh" /opt/concert/bin/
install -m 0644 "$here"/systemd/* /etc/systemd/system/
systemctl daemon-reload
systemctl enable concert-settings.service >/dev/null 2>&1
systemctl enable --now concert-certificate.timer concert-restart-unhealthy.timer >/dev/null 2>&1
# Restarted, so a changed interval is in force from this deploy on (30 s became 5 s on 4 Dec, 17-14 F2).
systemctl restart concert-restart-unhealthy.timer

# The first deploy gets the certificate; later ones leave it to the timer.
[ -s /opt/concert/tls/fullchain.pem ] || /opt/concert/bin/renew-certificate.sh
