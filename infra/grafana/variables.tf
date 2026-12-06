# The values of this stack go in `infra/grafana/production.tfvars` (not committed).
variable "grafana_url" {
  type        = string
  description = "The stack, as https://<stack>.grafana.net."
}

variable "sm_url" {
  type        = string
  description = "Synthetic Monitoring's API for the stack's region (the plugin's apiHost setting)."
}

variable "site_url" {
  type        = string
  description = "The public site, as https://<domain>: the uptime check calls <site_url>/api/health through CloudFront."
}

variable "alert_email" {
  type        = string
  description = "Where warnings are emailed (low-level 7)."
}

variable "irm_username" {
  type        = string
  description = "The Grafana user whose IRM phone app gets the critical alerts."
}
