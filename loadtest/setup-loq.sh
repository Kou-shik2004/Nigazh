#!/usr/bin/env bash
# Once, on the staging host (Ubuntu): k6 as a plain program, from Grafana's own apt repository
# (https://grafana.com/docs/k6/latest/set-up/install-k6/), then the CPUs to split.
set -euo pipefail

curl -fsSL https://dl.k6.io/key.gpg | sudo gpg --dearmor --yes -o /usr/share/keyrings/k6-archive-keyring.gpg
echo "deb [signed-by=/usr/share/keyrings/k6-archive-keyring.gpg] https://dl.k6.io/deb stable main" |
  sudo tee /etc/apt/sources.list.d/k6.list >/dev/null
sudo apt-get update
sudo apt-get install -y k6
k6 version

echo "CPUs: $(nproc). The default split is 0-11 for the app and 12-15 for k6."
echo "Check which numbers share a core, then set LOADTEST_APP_CPUS and LOADTEST_K6_CPUS in .env if needed:"
lscpu -e=CPU,CORE
