# Production's Grafana Cloud stack (low-level 7; ticket 18-09): the alert rules and dashboards the local Grafana loads
# from the repo, uploaded from the same files, plus what exists only there (contact points, the uptime check, the
# usage warnings). A root of its own, apart from `infra/`: a Grafana change never plans the AWS side, and the
# Grafana tokens are never needed for an AWS change. Run from the repo root, as `infra/README.md` says.
terraform {
  required_version = ">= 1.11.0"
  required_providers {
    grafana = {
      source = "grafana/grafana"
      # 4.55.0 (13 Nov): the newest release older than the 7-day rule (standard 12) when this was written, 5 Dec.
      version = "4.55.0"
    }
  }
  # The same bucket as `infra/`, its own key. The state holds the alert email and the IRM link (the bucket is private
  # and encrypted); the tokens are never in it (provider settings are not stored).
  backend "s3" {
    key          = "concert/grafana.tfstate"
    region       = "ap-southeast-2"
    encrypt      = true
    use_lockfile = true
  }
}

# The tokens come from the environment, read from the parameter store each run (`infra/grafana/run.sh`):
# GRAFANA_AUTH, a service account token (Editor), and GRAFANA_SM_ACCESS_TOKEN, Synthetic Monitoring's own token.
provider "grafana" {
  url    = var.grafana_url
  sm_url = var.sm_url
}
