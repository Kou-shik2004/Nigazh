variable "domain" {
  description = "The owned domain (C8). The site is its bare name; CloudFront reaches the server at origin.<domain>."
  type        = string
}

variable "alert_email" {
  description = "Where the AWS-side alerts go (low-level 7)."
  type        = string
}

variable "github_subject" {
  description = <<-EOT
    The start of GitHub's OIDC subject for the repository that deploys. Nigazh (named BMS until 2 Dec) was made after
    15 July 2026, so GitHub puts the owner's and the repository's numeric IDs in it; a rename changes only the name
    part, so the subject is changed with it. Read it again with
    `gh api repos/<owner>/<repo>/actions/oidc/customization/sub`.
  EOT
  type        = string
  default     = "repo:Kou-shik2004@109598073/Nigazh@1465137225"
}

variable "db_master_password" {
  description = "RDS's master password. Write-only: sent to AWS, never stored in the state."
  type        = string
  sensitive   = true
  ephemeral   = true
}

variable "db_master_password_version" {
  description = "Raise it to send a new master password."
  type        = number
  default     = 1
}

variable "csp_report_uri" {
  description = "Sentry's security report address (frontend design 7)."
  type        = string
}

variable "csp_sentry_host" {
  description = "Sentry's ingest host the page sends errors to, as https://<host>."
  type        = string
}

variable "csp_faro_host" {
  description = "Grafana Cloud's Faro collector, as https://<host>."
  type        = string
}

variable "mail_dns_records" {
  description = "The SPF, DKIM and DMARC records Brevo asks for (3.20). Empty until Brevo has shown them."
  type = list(object({
    name  = string
    type  = string
    value = string
  }))
  default = []
}

variable "forward_email_txt" {
  description = "Forward Email's encrypted forwarding rule for help@ (`forward-email=...`, V1.1 17), from its /v1/encrypt API. Encrypted so the inbox it forwards to is in no public DNS record; kept in production.tfvars, out of git."
  type        = string
}
