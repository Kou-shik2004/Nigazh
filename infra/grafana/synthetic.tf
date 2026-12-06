# The outside uptime check (low-level 7): `GET /api/health` through CloudFront every minute from two probe places,
# about 86,000 runs a month, under the free 100,000. "Site down" (`observability/grafana/cloud/alerts.yaml`) reads its
# `probe_success` by the job name below.
data "grafana_synthetic_monitoring_probes" "all" {}

resource "grafana_synthetic_monitoring_check" "site_health" {
  job     = "Site health"
  target  = "${var.site_url}/api/health"
  enabled = true
  # The two public probe places nearest the server (Sydney).
  probes = [
    data.grafana_synthetic_monitoring_probes.all.probes.Sydney,
    data.grafana_synthetic_monitoring_probes.all.probes.Singapore,
  ]
  frequency = 60000
  settings {
    http {
      method              = "GET"
      valid_status_codes  = [200]
      fail_if_not_ssl     = true
      no_follow_redirects = true
    }
  }
}
